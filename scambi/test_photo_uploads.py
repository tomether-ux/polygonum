from datetime import timedelta
from io import BytesIO
from unittest.mock import patch

from cloudinary import CloudinaryResource
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from scambio_sito.upload_limits import MAX_MULTIPART_BYTES, MAX_PHOTO_BYTES

from .admin import AnnuncioAdminForm
from .models import Annuncio, Categoria, Provincia, UserProfile
from .upload_validation import validate_announcement_photo


def photo_upload(fmt='JPEG'):
    with BytesIO() as data:
        Image.new('RGB', (32, 24), 'navy').save(data, format=fmt)
        name = 'foto.heic' if fmt == 'HEIF' else f'foto.{fmt.lower()}'
        return SimpleUploadedFile(name, data.getvalue(), content_type='application/octet-stream')


class UploadValidationTests(SimpleTestCase):
    def test_mobile_and_web_photos_are_accepted_by_contents_and_rewound(self):
        for fmt in ('JPEG', 'PNG', 'WEBP', 'HEIF'):
            with self.subTest(format=fmt):
                upload = photo_upload(fmt)
                self.assertIs(validate_announcement_photo(upload), upload)
                self.assertEqual(upload.tell(), 0)
                self.assertFalse(upload.closed)

    def test_non_picture_with_photo_extension_is_rejected(self):
        upload = SimpleUploadedFile('foto.jpg', b'Appunti per lo scambio', content_type='image/jpeg')
        with self.assertRaisesMessage(ValidationError, 'non è una foto valida'):
            validate_announcement_photo(upload)

    def test_byte_and_pixel_limits_are_applied_independently(self):
        upload = photo_upload()
        with patch.object(upload, 'size', MAX_PHOTO_BYTES + 1):
            with self.assertRaisesMessage(ValidationError, 'massimo 10 MB'):
                validate_announcement_photo(upload)
        with patch('scambi.upload_validation.MAX_PHOTO_PIXELS', 500):
            with self.assertRaisesMessage(ValidationError, 'troppo grande in pixel'):
                validate_announcement_photo(upload)

    def test_oversized_multipart_is_rejected_before_csrf_or_view(self):
        response = Client(enforce_csrf_checks=True).post(
            reverse('crea_annuncio'), {}, CONTENT_LENGTH=str(MAX_MULTIPART_BYTES + 1),
        )
        self.assertContains(response, 'Caricamento troppo grande', status_code=413)


class AnnouncementUploadWorkflowTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='foto-test')
        province = Provincia.objects.create(
            sigla='MI', nome='Milano', regione='Lombardia', latitudine=45.46, longitudine=9.19,
        )
        UserProfile.objects.create(user=self.user, provincia_obj=province)
        self.categoria = Categoria.objects.create(nome='Foto test')
        self.client.force_login(self.user)
        self.data = {
            'titolo': 'Pedale per chitarra',
            'descrizione': 'Funziona bene',
            'categoria': self.categoria.pk,
            'tipo': 'offro',
            'fascia_prezzo': 'v3',
            'condizione': 'usato',
            'metodo_scambio': 'entrambi',
        }

    @staticmethod
    def invalid_upload():
        return SimpleUploadedFile('foto.jpg', b'Appunti per lo scambio', content_type='image/jpeg')

    def listing(self):
        return Annuncio.objects.create(
            utente=self.user, categoria=self.categoria, titolo=self.data['titolo'],
            descrizione=self.data['descrizione'], tipo='offro', fascia_prezzo='v3',
        )

    @patch('cloudinary.uploader.upload_resource')
    def test_invalid_foto_does_not_create_or_modify_announcement(self, cloud_upload):
        create = self.client.post(reverse('crea_annuncio'), {**self.data, 'immagine': self.invalid_upload()})
        self.assertEqual(create.context['form'].errors.as_data()['immagine'][0].code, 'photo_format')
        self.assertFalse(Annuncio.objects.exists())

        listing = self.listing()
        edit = self.client.post(
            reverse('modifica_annuncio', args=[listing.pk]),
            {**self.data, 'titolo': 'Titolo nuovo', 'immagine': self.invalid_upload()},
        )
        self.assertEqual(edit.context['form'].errors.as_data()['immagine'][0].code, 'photo_format')
        listing.refresh_from_db()
        self.assertEqual(listing.titolo, self.data['titolo'])
        self.assertEqual(listing.modifiche_effettuate, 0)
        cloud_upload.assert_not_called()

    @patch('cloudinary.uploader.upload_resource')
    def test_republish_rejects_bad_file_without_changing_expiration(self, cloud_upload):
        listing = self.listing()
        expired_at = timezone.now() - timedelta(days=61)
        Annuncio.objects.filter(pk=listing.pk).update(
            pubblicato_at=expired_at, scaduto_at=timezone.now(), attivo=False,
        )
        response = self.client.post(
            reverse('ripubblica_annuncio', args=[listing.pk]), {'immagine': self.invalid_upload()},
        )
        self.assertEqual(response.context['form'].errors.as_data()['immagine'][0].code, 'photo_format')
        listing.refresh_from_db()
        self.assertEqual(listing.pubblicato_at, expired_at)
        self.assertFalse(listing.attivo)
        cloud_upload.assert_not_called()

    @patch('scambi.models.Annuncio.trigger_moderation')
    @patch('cloudinary.uploader.upload_resource')
    def test_valid_heic_still_reaches_cloudinary_and_enters_moderation(self, cloud_upload, moderation):
        cloud_upload.return_value = CloudinaryResource(public_id='annunci/test', version='1', format='heic')
        response = self.client.post(reverse('crea_annuncio'), {**self.data, 'immagine': photo_upload('HEIF')})
        self.assertRedirects(response, reverse('lista_annunci'), fetch_redirect_response=False)
        cloud_upload.assert_called_once()
        moderation.assert_called_once()
        self.assertEqual(Annuncio.objects.get().moderation_status, 'pending')

    def test_admin_rejects_new_invalid_upload_too(self):
        form = AnnuncioAdminForm(
            data={**self.data, 'utente': self.user.pk}, files={'immagine': self.invalid_upload()},
        )
        self.assertFalse(form.is_valid())
        self.assertEqual(form.errors.as_data()['immagine'][0].code, 'photo_format')
