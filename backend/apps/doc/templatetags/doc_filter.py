# coding:utf-8
# 文档自定义模板过滤器

from django import template
from django.utils.translation import gettext_lazy as _
from django.utils.html import escape, mark_safe, strip_tags
from backend.apps.doc.models import Doc
import html
import re
import os
import json
import markdown
from django.conf import settings

register = template.Library()

# 获取文档的子文档
@register.filter(name='get_next_doc')
def get_next_doc(value):
    data = Doc.objects.filter(parent_doc=value,status=1).values('id','name').order_by('sort')
    return data

# 获取文档的上级文档名称
@register.filter(name='get_doc_parent')
def get_doc_parent(value):
    if int(value) != 0:
        try:
            data = Doc.objects.get(id=int(value))
        except Exception:
            data = _('无上级文档')
        return data
    else:
        return _('无上级文档')

# 获取文档的下一篇文档
@register.filter(name='get_doc_next')
def get_doc_next(value):
    try:
        doc_id = value
        doc = Doc.objects.get(id=int(doc_id))
        docs = Doc.objects.filter(
            parent_doc=doc.parent_doc,
            status=1
        ).order_by('sort')
        docs_list = [d.id for d in docs]

        subdoc = Doc.objects.filter(parent_doc=doc.id, status=1)

        if subdoc.count() == 0:
            if docs_list.index(doc.id) == len(docs_list) - 1:
                try:
                    parentdoc = Doc.objects.get(id=doc.parent_doc)
                    parents = Doc.objects.filter(parent_doc=parentdoc.parent_doc, status=1).order_by('sort')
                    parent_list = [d.id for d in parents]
                except Exception:
                    return None
                if parent_list.index(parentdoc.id) == len(parent_list) - 1:
                    try:
                        parentdoc2 = Doc.objects.get(id=parentdoc.parent_doc)
                        parents2 = Doc.objects.filter(parent_doc=parentdoc2.parent_doc, status=1).order_by('sort')
                        parent_list2 = [d.id for d in parents2]
                    except Exception:
                        return None
                    if parent_list2.index(parentdoc2.id) == len(parent_list2) - 1:
                        next_doc = None
                        return next_doc
                    else:
                        next_id = parent_list2[parent_list2.index(parentdoc2.id) + 1]
                        return next_id
                else:
                    next_id = parent_list[parent_list.index(parentdoc.id) + 1]
                    return next_id
            else:
                next_id = docs_list[docs_list.index(doc.id) + 1]
                next_doc = Doc.objects.get(id=next_id)
                return next_doc.id
        else:
            next_doc = subdoc.order_by('sort')[0]
            return next_doc.id
    except Exception as e:
        pass

# 获取文档的上一篇文档
@register.filter(name='get_doc_previous')
def get_doc_previous(value):
    try:
        doc_id = value
        doc = Doc.objects.get(id=int(doc_id))
        docs = Doc.objects.filter(parent_doc=doc.parent_doc, status=1).order_by('sort')
        docs_list = [d.id for d in docs]
        if docs_list.index(doc.id) == 0:
            if doc.parent_doc == 0:
                previous = None
                return previous
            else:
                previous = Doc.objects.get(id=doc.parent_doc)
                return previous.id
        else:
            previou_id = docs_list[docs_list.index(doc.id) - 1]
            previous = Doc.objects.get(id=previou_id)
            previous_subdoc = Doc.objects.filter(parent_doc=previous.id, status=1).order_by('-sort')
            if previous_subdoc.count() == 0:
                return previou_id
            else:
                previous = previous_subdoc[:1][0]
                parent_list = Doc.objects.filter(parent_doc=previous.id, status=1).order_by('-sort')
                if parent_list.count() == 0:
                    return previous.id
                else:
                    previous = parent_list[:1][0]
                    return previous.id
    except Exception as e:
        import traceback
        print(traceback.print_exc())


# 获取内容的关键词上下文
@register.filter(name='get_key_context')
def get_key_context(value,args):
    value = value.replace('\n','') if value is not None else ''
    p = re.compile(args,flags=re.IGNORECASE)
    value_list = []
    for m in p.finditer(value):
        start_point = m.start() - 20
        if start_point < 0:
            start_point = 0
        end_point = m.end()+20
        value_list.append(value[start_point:end_point])
    if len(value_list) > 0:
        r = "…".join(value_list)
        if len(r) > 200:
            r = r[0:200]
    else:
        r = value[0:200]
    return r

# 摘取文档部分正文
@register.filter(name='remove_doc_tag')
def remove_doc_tag(doc):
    source = doc.pre_content or ''
    try:
        result = strip_tags(markdown.markdown(source))[:300]
    except Exception as e:
        result = source[:300]
    result = result.replace("&nbsp;",'')
    return result


def _highlight_plain_text(text, query):
    """Escape plain text, then wrap case-insensitive query matches in <mark>."""
    text = '' if text is None else str(text)
    query = (query or '').strip()
    if not query:
        return escape(text)
    parts = re.split('(' + re.escape(query) + ')', text, flags=re.IGNORECASE)
    out = []
    for part in parts:
        if part.lower() == query.lower():
            out.append('<mark class="ispace-search-hit">' + escape(part) + '</mark>')
        else:
            out.append(escape(part))
    return mark_safe(''.join(out))


@register.filter(name='highlight_search')
def highlight_search(value, query):
    """Highlight the query in a plain-text title."""
    return _highlight_plain_text(value, query)


@register.filter(name='search_snippet')
def search_snippet(doc, query):
    """Render a Markdown source document as a plain-text, highlighted search snippet."""
    source = getattr(doc, 'pre_content', None) or ''
    try:
        plain = strip_tags(markdown.markdown(source))
    except Exception:
        plain = source
    plain = html.unescape(plain)
    plain = re.sub(r'\s+', ' ', plain).strip()[:200]
    return _highlight_plain_text(plain, query)

# ---------------------------------------------------------------
# 前端构建产物解析（npm run build:frontend 生成 manifest.json）
# ---------------------------------------------------------------
_FRONTEND_MANIFEST = {'path': None, 'mtime': None, 'data': {}}


def _load_frontend_manifest():
    manifest_path = os.path.join(
        settings.BASE_DIR, 'frontend', 'static', 'dist', 'manifest.json'
    )
    try:
        mtime = os.path.getmtime(manifest_path)
    except OSError:
        return {}
    cache = _FRONTEND_MANIFEST
    if cache['path'] == manifest_path and cache['mtime'] == mtime:
        return cache['data']
    try:
        with open(manifest_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    cache.update(path=manifest_path, mtime=mtime, data=data)
    return data


@register.simple_tag(name='built_static')
def built_static(asset_path):
    """返回构建后的带哈希静态资源 URL；未构建时回退到原始路径。"""
    manifest = _load_frontend_manifest()
    mapped = manifest.get(asset_path, asset_path)
    return "{}{}".format(settings.STATIC_URL.rstrip('/') + '/', str(mapped).lstrip('/'))
