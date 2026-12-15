# 2026-12-15: 임베딩을 로컬 mpnet에서 OpenAI text-embedding-3-large(768차원)로 바꾸면서
# - embedding_pytorch → embedding (이제 PyTorch로 만들지 않음. 열 이름만 바꾸므로 데이터는 그대로)
# - embedding_model: 어떤 모델로 만든 벡터인지. 기존 벡터는 mpnet으로 표시해 vectorize_articles가 다시 만든다.

from django.db import migrations, models

OLD_MODEL = "paraphrase-multilingual-mpnet-base-v2"


def mark_existing(apps, schema_editor):
    Article = apps.get_model("news", "Article")
    Article.objects.filter(embedding__isnull=False).update(embedding_model=OLD_MODEL)


class Migration(migrations.Migration):

    dependencies = [
        ('news', '0012_article_published_at'),
    ]

    operations = [
        migrations.RenameField(model_name='article', old_name='embedding_pytorch', new_name='embedding'),
        migrations.AddField(
            model_name='article',
            name='embedding_model',
            field=models.CharField(blank=True, default='', max_length=64),
        ),
        migrations.RunPython(mark_existing, migrations.RunPython.noop),
    ]
