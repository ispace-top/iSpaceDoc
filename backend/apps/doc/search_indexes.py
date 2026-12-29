# coding:utf-8
# iSpaceDoc Haystack search indexes

from haystack import indexes
from backend.apps.doc.models import *


# 文档索引
class DocIndex(indexes.SearchIndex, indexes.Indexable):
    text = indexes.CharField(document=True, use_template=True, null=True)
    top_doc = indexes.IntegerField(model_attr='top_doc')
    modify_time = indexes.DateTimeField(model_attr='modify_time')
    # 可见性过滤所需字段（不参与全文检索）
    is_public = indexes.BooleanField(model_attr='is_public')
    owner_id = indexes.IntegerField(model_attr='create_user_id')
    doc_id = indexes.IntegerField(model_attr='pk')
    status = indexes.CharField()

    def get_model(self):
        return Doc

    def prepare_status(self, obj):
        if obj.is_deleted:
            return 'deleted'
        return 'published' if obj.status == 1 else 'draft'

    def index_queryset(self, using=None):
        return self.get_model().objects.filter(status=1, is_deleted=False)
