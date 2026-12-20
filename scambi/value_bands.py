"""Value bands: legacy identifiers stay distinct until an explicit migration."""

BANDS = [
    ('v1', 'Minima', 'Fino a 25 €'),
    ('v2', 'Bassa', 'Oltre 25–60 €'),
    ('v3', 'Medio-bassa', 'Oltre 60–150 €'),
    ('v4', 'Media', 'Oltre 150–400 €'),
    ('v5', 'Medio-alta', 'Oltre 400–900 €'),
    ('v6', 'Alta', 'Oltre 900–2.000 €'),
    ('v7', 'Molto alta', 'Oltre 2.000 €'),
]
LEGACY_CHOICES = [('economico', 'Economico'), ('basso', 'Basso'),
                  ('medio', 'Medio'), ('alto', 'Alto'), ('premium', 'Premium')]
CHOICES = [(code, label) for code, label, _ in BANDS]
INPUT_CHOICES = [(code, f'{label} · {interval}') for code, label, interval in BANDS]

# Lower bounds of both historical and current bands, used only to order
# listings. They never assign or change a listing's price/band.
BAND_SORT_MINIMUM = {
    'economico': 0, 'basso': 20, 'medio': 50, 'alto': 150, 'premium': 500,
    'v1': 0, 'v2': 25, 'v3': 60, 'v4': 150, 'v5': 400, 'v6': 900, 'v7': 2000,
}


def order_by_value_band(queryset, *, descending=False):
    from django.db.models import Case, F, IntegerField, Value, When
    queryset = queryset.annotate(
        _band_sort=Case(
            *(When(fascia_prezzo=code, then=Value(minimum))
              for code, minimum in BAND_SORT_MINIMUM.items()),
            default=Value(None),
            output_field=IntegerField(),
        )
    )
    rank = F('_band_sort')
    return queryset.order_by(
        rank.desc(nulls_last=True) if descending else rank.asc(nulls_last=True),
        '-pubblicato_at', 'pk',
    )


def adjacent(first, second):
    codes = [code for code, _, _ in BANDS]
    return first in codes and second in codes and abs(codes.index(first) - codes.index(second)) == 1


def bands_for(announcement):
    if not announcement:
        return set()
    first = getattr(announcement, 'fascia_prezzo', None)
    second = getattr(announcement, 'fascia_secondaria', None)
    known = dict(CHOICES + LEGACY_CHOICES)
    result = {first} if first in known else set()
    if second and adjacent(first, second):
        result.add(second)
    return result


def common_bands(announcements):
    groups = [bands_for(item) for item in announcements]
    return set.intersection(*groups) if groups else set()


def chain_is_equal(chain):
    # Only the offered objects travel around the chain; a wanted listing is
    # a search criterion, not an additional object being exchanged.
    exchanges = chain.get('scambi_opzioni') or []
    if exchanges:
        # Existence of a common band, without enumerating every combination.
        groups = [set().union(*(bands_for(option.get('offerta'))
                               for option in exchange.get('opzioni', [])))
                  for exchange in exchanges]
        return bool(set.intersection(*groups))
    return bool(common_bands([row.get('offerta') for row in chain.get('utenti', [])]))
