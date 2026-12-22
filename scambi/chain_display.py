"""Presentation helpers for the already-computed exchange options."""


def filter_and_window_chains(chains, *, filters, user_id=None, page=None,
                             page_size=None, per_length_limit=None,
                             focus_cycle_id=None):
    """Count eligible pre-computed chains before selecting the displayed page.

    Only the requested user's converted candidates are inspected. This is
    presentation filtering, not matching or cycle recalculation.
    """
    from django.core.paginator import Paginator
    from .value_bands import chain_is_equal

    eligible = []
    seen = set()
    totals = {length: 0 for length in range(2, 7)}
    for chain in chains:
        users = tuple(sorted(participant['user'].id for participant in chain.get('utenti', [])))
        length = len(users)
        if length not in totals or (user_id is not None and int(user_id) not in users):
            continue
        if users in seen:
            continue
        if not filters.get('include_synonyms') and chain.get('usa_sinonimi'):
            continue
        if filters.get('exact_only') and (chain.get('usa_sinonimi') or chain.get('ha_match_parziali')):
            continue
        if filters.get('equal_only') and not chain_is_equal(chain):
            continue
        seen.add(users)
        eligible.append(chain)
        totals[length] += 1

    total = len(eligible)
    page_obj = None
    focus = str(focus_cycle_id) if focus_cycle_id is not None else None
    if page_size is not None:
        size = min(max(1, int(page_size)), 200)
        try:
            requested_page = max(1, int(page or 1))
        except (TypeError, ValueError):
            requested_page = 1
        if focus is not None and page in (None, ''):
            for index, chain in enumerate(eligible):
                if str(chain.get('id_ciclo')) == focus:
                    requested_page = index // size + 1
                    break
        page_obj = Paginator(eligible, size).get_page(requested_page)
        visible = list(page_obj.object_list)
    elif per_length_limit is not None:
        limit = min(max(1, int(per_length_limit)), 100)
        visible = []
        for length in totals:
            group = [chain for chain in eligible if len(chain['utenti']) == length]
            sample = group[:limit]
            if focus is not None and not any(str(chain.get('id_ciclo')) == focus for chain in sample):
                selected = next((chain for chain in group if str(chain.get('id_ciclo')) == focus), None)
                if selected is not None and sample:
                    sample[-1] = selected
            visible.extend(sample)
    else:
        visible = eligible
    return visible, total, totals, page_obj


def _unique_offers(options):
    seen = set()
    result = []
    for pair in sorted(options, key=lambda pair: not pair.get('selezionata', False)):
        offer = pair.get('offerta')
        if offer and offer.id not in seen:
            result.append(offer)
            seen.add(offer.id)
    return result


def phone_exchange_steps(chain, viewer_id):
    """Each row is one participant; received objects belong to its incoming edge."""
    participants = chain.get('utenti', [])
    if not participants:
        return []
    edges = chain.get('scambi_opzioni', [])
    incoming = {str(edge['a_user']): edge for edge in edges}
    outgoing = {str(edge['da_user']): edge for edge in edges}
    steps = []
    for index, participant in enumerate(participants):
        user = participant['user']
        previous = participants[index - 1]
        receive_edge = incoming.get(str(user.id), {})
        offer_edge = outgoing.get(str(user.id), {})
        received = _unique_offers(receive_edge.get('opzioni', []))
        offered = _unique_offers(offer_edge.get('opzioni', []))
        if not received and previous.get('offerta'):
            received = [previous['offerta']]
        if not offered and participant.get('offerta'):
            offered = [participant['offerta']]
        pairs = []
        seen_pairs = set()
        for pair in receive_edge.get('opzioni', []):
            offer, wanted = pair.get('offerta'), pair.get('richiesta')
            if offer and wanted and (wanted.id, offer.id) not in seen_pairs:
                pairs.append({'request': wanted, 'offer': offer})
                seen_pairs.add((wanted.id, offer.id))
        if not pairs and participant.get('richiede') and received:
            pairs.append({'request': participant['richiede'], 'offer': received[0]})
        steps.append({
            'user': user,
            'mine': str(user.id) == str(viewer_id),
            'sender_name': 'te' if str(previous['user'].id) == str(viewer_id) else previous['user'].username,
            'offered': offered,
            'received': received,
            'matches': pairs,
        })
    return steps


def saved_chain_preview(snapshot, viewer):
    """Display a saved snapshot, even if its live announcements have changed."""
    def title(value):
        if isinstance(value, dict):
            return value.get('titolo') or ''
        if isinstance(value, str):
            return value.split(' - offro: ', 1)[-1]
        return ''

    def safe_list(value):
        return value if isinstance(value, list) else []

    participants = []
    offered = received = ''
    for participant in safe_list(snapshot.get('utenti')):
        if not isinstance(participant, dict):
            continue
        user = participant.get('user')
        name = user.get('username') if isinstance(user, dict) else user
        if isinstance(name, str) and name not in participants:
            participants.append(name)
    for edge in safe_list(snapshot.get('scambi_opzioni')):
        if not isinstance(edge, dict):
            continue
        options = [option for option in safe_list(edge.get('opzioni')) if isinstance(option, dict)]
        if not options:
            continue
        selected = next((option for option in options if option.get('selezionata')), options[0])
        if str(edge.get('da_user')) == str(viewer.pk):
            offered = title(selected.get('offerta'))
        if str(edge.get('a_user')) == str(viewer.pk):
            received = title(selected.get('offerta'))
    return {'participants': participants, 'offered': offered, 'received': received}
