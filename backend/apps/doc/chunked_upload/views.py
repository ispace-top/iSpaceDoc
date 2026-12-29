"""分片上传 API 视图（带归属校验、大小/类型/分片数限制）。

流程：初始化 → 上传分片 → 完成后通过 StorageBackend 组装保存。
"""
import logging
import os

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse, HttpResponseBadRequest
from django.views.decorators.csrf import csrf_exempt

from backend.apps.admin.models import SysSetting
from backend.apps.doc.chunked_upload.models import ChunkedUpload
from backend.apps.doc.storage import get_storage
from backend.apps.doc.storage.security import (
    generate_storage_key, sanitize_filename, detect_content_type,
)

logger = logging.getLogger(__name__)

MAX_CHUNKS = 2000
MIN_CHUNK_SIZE = 64 * 1024
DEFAULT_MAX_SIZE_MB = 50


def _limits():
    """读取附件大小/后缀限制（与普通附件上传保持一致）。"""
    try:
        size_mb = int(SysSetting.objects.get(types='doc', name='attachment_size').value)
        if size_mb <= 0:
            size_mb = DEFAULT_MAX_SIZE_MB
    except Exception:
        size_mb = DEFAULT_MAX_SIZE_MB
    try:
        suffixes = [
            s.strip().lower()
            for s in SysSetting.objects.get(types='doc', name='attachment_suffix').value.split(',')
            if s.strip()
        ] or ['zip']
    except Exception:
        suffixes = ['zip']
    return size_mb * 1024 * 1024, suffixes


def _mime_matches_extension(ext: str, detected: str) -> bool:
    if detected == "application/octet-stream":
        return True
    mapping = {
        "jpg": "jpeg", "jpeg": "jpeg", "png": "png", "gif": "gif", "bmp": "bmp",
        "webp": "webp", "tiff": "tiff", "tif": "tiff",
        "pdf": "pdf", "rar": "x-rar-compressed",
        "zip": "zip", "docx": "zip", "xlsx": "zip", "pptx": "zip",
    }
    expected = mapping.get(ext)
    if not expected:
        return True
    subtype = detected.split("/")[-1]
    if subtype == "jpeg":
        subtype = "jpeg"
    return subtype == expected


def _get_chunk_dir(upload_id: str) -> str:
    return os.path.join(settings.MEDIA_ROOT, "chunks", str(upload_id))


@csrf_exempt
@login_required
def chunked_upload_init(request):
    """初始化分片上传会话。

    POST /api/upload/chunked/init/
    Body: {filename, file_size, chunk_size, content_type?}
    """
    if request.method != "POST":
        return JsonResponse({"error": "仅支持 POST"}, status=405)

    filename = request.POST.get("filename") or request.GET.get("filename") or ""
    file_size = _parse_int(request.POST.get("file_size", "0"))
    chunk_size = _parse_int(request.POST.get("chunk_size", str(1024 * 1024 * 5)))
    content_type = request.POST.get("content_type", "")

    from backend.apps.doc.attachment_access import doc_for_upload
    doc, doc_error = doc_for_upload(request.user, request.POST.get("doc_id"))
    if doc_error:
        return JsonResponse({"error": doc_error}, status=403)

    if not filename or file_size <= 0:
        return HttpResponseBadRequest("缺少 filename 或 file_size 参数")

    filename = sanitize_filename(filename)
    if not filename or "." not in filename:
        return HttpResponseBadRequest("文件名无效")
    ext = filename.rsplit(".", 1)[-1].lower()
    max_bytes, suffixes = _limits()
    if ext not in suffixes:
        return HttpResponseBadRequest("不支持的文件格式")
    if file_size > max_bytes:
        return HttpResponseBadRequest("文件大小超出限制")
    if chunk_size < MIN_CHUNK_SIZE or chunk_size > max_bytes:
        return HttpResponseBadRequest("分片大小不合法")
    total_chunks = max(1, (file_size + chunk_size - 1) // chunk_size)
    if total_chunks > MAX_CHUNKS:
        return HttpResponseBadRequest("分片数量过多")

    upload = ChunkedUpload.objects.create(
        filename=filename,
        file_size=file_size,
        chunk_size=chunk_size,
        total_chunks=total_chunks,
        content_type=content_type[:128],
        user=request.user,
        doc=doc,
    )
    os.makedirs(_get_chunk_dir(upload.upload_id), exist_ok=True)

    return JsonResponse({
        "upload_id": str(upload.upload_id),
        "total_chunks": total_chunks,
        "chunk_size": chunk_size,
        "max_bytes": max_bytes,
    })


@csrf_exempt
@login_required
def chunked_upload_chunk(request, upload_id: str):
    """上传单个分片（仅 upload 所属用户，校验分片大小与索引）。"""
    if request.method != "POST":
        return JsonResponse({"error": "仅支持 POST"}, status=405)

    upload = _get_upload(upload_id, request.user)
    if upload is None:
        return HttpResponseBadRequest("无效的上传会话")
    if upload.status != "uploading":
        return HttpResponseBadRequest("上传会话已结束")

    chunk_index = _parse_int(request.POST.get("chunk_index", "-1"))
    if chunk_index < 0 or chunk_index >= upload.total_chunks:
        return HttpResponseBadRequest("缺少或非法的 chunk_index 参数")

    chunk_file = request.FILES.get("file")
    if not chunk_file:
        return HttpResponseBadRequest("缺少分片文件")
    if chunk_file.size > upload.chunk_size:
        return HttpResponseBadRequest("分片大小超过约定值")

    chunk_dir = _get_chunk_dir(upload_id)
    os.makedirs(chunk_dir, exist_ok=True)
    chunk_path = os.path.join(chunk_dir, f"chunk_{chunk_index}")
    with open(chunk_path, "wb") as dst:
        for data in chunk_file.chunks(8192):
            dst.write(data)

    chunks = upload.uploaded_chunks or []
    if chunk_index not in chunks:
        chunks.append(chunk_index)
        upload.uploaded_chunks = chunks
        upload.save(update_fields=["uploaded_chunks", "updated_at"])

    return JsonResponse({
        "chunk_index": chunk_index,
        "uploaded_count": len(chunks),
        "total_chunks": upload.total_chunks,
        "progress": round(upload.progress, 1),
        "is_ready": upload.is_ready,
    })


@csrf_exempt
@login_required
def chunked_upload_complete(request, upload_id: str):
    """完成分片上传：校验实际大小/文件类型后组装保存。"""
    if request.method != "POST":
        return JsonResponse({"error": "仅支持 POST"}, status=405)

    upload = _get_upload(upload_id, request.user)
    if upload is None:
        return HttpResponseBadRequest("无效的上传会话")
    if upload.status != "uploading":
        return HttpResponseBadRequest("上传会话已结束")

    if not upload.is_ready:
        missing = upload.total_chunks - len(upload.uploaded_chunks or [])
        return JsonResponse({
            "error": f"上传未完成，还缺少 {missing} 个分片",
            "uploaded_chunks": upload.uploaded_chunks,
            "total_chunks": upload.total_chunks,
        }, status=400)

    chunk_dir = _get_chunk_dir(upload_id)
    assembled_path = os.path.join(chunk_dir, "assembled")
    try:
        actual_size = 0
        with open(assembled_path, "wb") as out:
            for i in range(upload.total_chunks):
                chunk_path = os.path.join(chunk_dir, f"chunk_{i}")
                if not os.path.exists(chunk_path):
                    return HttpResponseBadRequest(f"分片 {i} 缺失，请重新上传")
                with open(chunk_path, "rb") as chunk_f:
                    while True:
                        data = chunk_f.read(64 * 1024)
                        if not data:
                            break
                        actual_size += len(data)
                        if actual_size > upload.file_size:
                            return HttpResponseBadRequest("实际上传大小超过声明大小")
                        out.write(data)

        if actual_size != upload.file_size:
            return HttpResponseBadRequest("实际上传大小与声明大小不一致")

        ext = upload.filename.rsplit(".", 1)[-1].lower()
        with open(assembled_path, "rb") as f:
            detected = detect_content_type(f.read(512))
        if not _mime_matches_extension(ext, detected):
            return HttpResponseBadRequest("文件内容与扩展名不匹配")
        if ext == "zip" or detected == "application/zip":
            from backend.apps.admin.utils import is_zip_bomb
            if is_zip_bomb(assembled_path):
                return HttpResponseBadRequest("检测到可能的 ZIP 炸弹")
            with open(assembled_path, "rb") as f:
                f.seek(0)
        # 通过 StorageBackend 上传
        storage = get_storage()
        storage_key = generate_storage_key(prefix="attachments", extension=ext)
        with open(assembled_path, "rb") as f:
            result = storage.upload(f, storage_key, content_type=detected)

        upload.status = "completed"
        upload.storage_key = storage_key
        upload.save(update_fields=["status", "storage_key", "updated_at"])

        # 本地存储时创建 Attachment 记录，便于附件管理及按文档权限预览
        if getattr(storage, "name", "") == "local":
            from backend.apps.doc.models import Attachment
            from backend.apps.doc.util_upload_file import fileSizeFormat
            attachment = Attachment.objects.create(
                file_name=upload.filename,
                file_size=fileSizeFormat(actual_size),
                file_path=storage_key,
                user=request.user,
                doc=upload.doc,
            )
            upload.attachment_id = attachment.pk
            upload.save(update_fields=["attachment_id"])
    except Exception:
        logger.exception("分片上传完成阶段失败")
        return JsonResponse({"error": "文件组装失败"}, status=500)
    finally:
        _cleanup_chunks(chunk_dir)

    return JsonResponse({
        "success": True,
        "url": result.url,
        "storage_key": storage_key,
        "file_size": upload.file_size,
        "filename": upload.filename,
        "attachment_id": upload.attachment_id,
        "doc_id": upload.doc_id,
    })


@csrf_exempt
@login_required
def chunked_upload_abort(request, upload_id: str):
    """取消分片上传并清理已上传分片（仅本人）。"""
    if request.method not in ("DELETE", "POST"):
        return JsonResponse({"error": "仅支持 DELETE"}, status=405)

    upload = _get_upload(upload_id, request.user)
    if upload is None:
        return JsonResponse({"error": "无效的上传会话"}, status=400)

    _cleanup_chunks(_get_chunk_dir(upload_id))
    upload.delete()
    return JsonResponse({"deleted": True})


@login_required
def chunked_upload_status(request, upload_id: str):
    """查询上传进度（仅本人）。"""
    upload = _get_upload(upload_id, request.user)
    if upload is None:
        return HttpResponseBadRequest("无效的上传会话")

    return JsonResponse({
        "upload_id": str(upload.upload_id),
        "filename": upload.filename,
        "file_size": upload.file_size,
        "total_chunks": upload.total_chunks,
        "uploaded_chunks": upload.uploaded_chunks,
        "progress": round(upload.progress, 1),
        "is_ready": upload.is_ready,
        "status": upload.status,
    })


def _get_upload(upload_id: str, user):
    try:
        return ChunkedUpload.objects.get(upload_id=upload_id, user=user)
    except (ChunkedUpload.DoesNotExist, ValueError):
        return None


def _cleanup_chunks(chunk_dir: str):
    try:
        if os.path.isdir(chunk_dir):
            import shutil
            shutil.rmtree(chunk_dir)
    except OSError:
        logger.warning("无法清理分片临时目录: %s", chunk_dir)


def _parse_int(val) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return 0
