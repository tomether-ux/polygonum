from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import UploadedFile
from PIL import Image, UnidentifiedImageError
from pillow_heif import register_heif_opener

from scambio_sito.upload_limits import MAX_PHOTO_BYTES


register_heif_opener(thumbnails=False, depth_images=False, aux_images=False)

PHOTO_ACCEPT = 'image/*,.heic,.heif'
PHOTO_FORMATS = ('JPEG', 'PNG', 'WEBP', 'GIF', 'AVIF', 'HEIF')
MAX_PHOTO_PIXELS = 50_000_000  # Allows standard 48 MP phone photos.
MAX_PHOTO_SIDE = 12_000


def validate_announcement_photo(photo):
    """Inspect only new uploads, before an announcement can send them to Cloudinary."""
    if not isinstance(photo, UploadedFile):
        # A pre-existing Cloudinary reference (or no image) is not an upload.
        return photo
    if not 0 < photo.size <= MAX_PHOTO_BYTES:
        raise ValidationError('Carica una foto valida di massimo 10 MB.', code='photo_size')

    try:
        photo.seek(0)
        with Image.open(photo, formats=PHOTO_FORMATS) as image:
            width, height = image.size
            if not (0 < width <= MAX_PHOTO_SIDE and 0 < height <= MAX_PHOTO_SIDE) or (
                width * height > MAX_PHOTO_PIXELS
            ):
                raise ValidationError(
                    'La foto è troppo grande in pixel. Salva una copia a risoluzione più bassa.',
                    code='photo_dimensions',
                )
            if getattr(image, 'n_frames', 1) != 1:
                raise ValidationError(
                    'Carica una foto singola, non un’immagine animata o una sequenza.',
                    code='photo_frames',
                )
            # Inspect the image structure without decoding a full-size raster in memory.
            image.verify()
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise ValidationError(
            'La foto è troppo grande in pixel. Salva una copia a risoluzione più bassa.',
            code='photo_dimensions',
        ) from exc
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, EOFError) as exc:
        raise ValidationError(
            'Il file non è una foto valida. Usa JPEG, PNG, WebP, GIF, AVIF o HEIC.',
            code='photo_format',
        ) from exc
    finally:
        photo.seek(0)
    return photo


class AnnouncementPhotoValidationMixin:
    def clean_immagine(self):
        return validate_announcement_photo(self.cleaned_data.get('immagine'))
