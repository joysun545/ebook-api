from django.db import migrations


def hold_unchecked_publications(apps, schema_editor):
    db = schema_editor.connection.alias
    books = apps.get_model('books', 'Book').objects.using(db)
    held = apps.get_model('books', 'HeldPublication').objects.using(db)
    # Preserve the original share key, revision, page references and separate draft.
    while True:
        batch = list(books.filter(published__isnull=False).order_by('pk').values_list('pk', 'published')[:50])
        if not batch:
            break
        held.bulk_create([held.model(book_id=pk, snapshot=payload) for pk, payload in batch])
        books.filter(pk__in=[pk for pk, _ in batch]).update(published=None)


class Migration(migrations.Migration):
    dependencies = [('books', '0011_publication_review')]
    operations = [migrations.RunPython(hold_unchecked_publications)]
