from django.db import migrations


def apply_categories(apps, schema_editor):
    Categoria = apps.get_model('scambi', 'Categoria')
    Annuncio = apps.get_model('scambi', 'Annuncio')
    db = schema_editor.connection.alias
    categories = Categoria.objects.using(db)
    obsolete = list(categories.select_for_update().filter(nome__iexact='ACCESSORI MOTORI'))
    if Annuncio.objects.using(db).filter(categoria_id__in=[item.pk for item in obsolete]).exists():
        raise RuntimeError('ACCESSORI MOTORI contiene annunci: ricollocarli prima di rimuovere la categoria.')
    for old, new in (
        ('ANIMALI', 'ANIMALI E ACCESSORI'),
        ('MOTORI', 'RICAMBI E ACCESSORI VEICOLI'),
    ):
        existing = categories.filter(nome__iexact=old)
        if existing.count() > 1 or (existing.exists() and categories.filter(nome__iexact=new).exists()):
            raise RuntimeError(f'Categorie duplicate: {old} / {new}')
        existing.update(nome=new)
    new_categories = {
        'ANIMALI E ACCESSORI': 'Articoli, giochi e accessori per animali domestici. Non animali vivi.',
        'BAMBINI E INFANZIA': 'Abbigliamento, giochi, passeggini e accessori per bambini.',
        'GIARDINO': 'Piante, vasi e attrezzature da giardino.',
        'FAI DA TE': 'Utensili, materiali e attrezzature per il fai da te.',
        'HOBBY E CREATIVITÀ': 'Disegno, pittura, cucito, modellismo e attività creative.',
    }
    for name, description in new_categories.items():
        if not categories.filter(nome__iexact=name).exists():
            categories.create(nome=name, descrizione=description)
        else:
            categories.filter(nome__iexact=name, descrizione='').update(descrizione=description)
    categories.filter(nome__iexact='RICAMBI E ACCESSORI VEICOLI', descrizione='').update(
        descrizione='Ricambi, componenti e accessori per auto, moto e altri veicoli.',
    )
    if obsolete:
        # Do not silently move/delete listings. The category row lock also
        # prevents new FK references on PostgreSQL until this transaction ends.
        categories.filter(pk__in=[item.pk for item in obsolete]).delete()


class Migration(migrations.Migration):
    dependencies = [('scambi', '0036_annuncio_value_bands')]
    # Avoid deleting any category (and its listings) created after deployment
    # if code is rolled back. The approved empty obsolete category can be
    # restored manually if necessary.
    operations = [migrations.RunPython(apply_categories, migrations.RunPython.noop)]
