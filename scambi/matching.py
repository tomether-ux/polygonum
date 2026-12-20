from .models import Annuncio, UserProfile
from django.contrib.auth.models import User
from django.db.models import Q
from collections import defaultdict
from functools import lru_cache
import logging
import re
import math

logger = logging.getLogger(__name__)

def trova_scambi_diretti():
    """Trova scambi diretti tra 2 persone (massima priorità) - VERSIONE OTTIMIZZATA"""
    logger.debug("\n🔄 === RICERCA SCAMBI DIRETTI OTTIMIZZATA (2 PERSONE) ===")

    # Ottimizzazione: Limita gli utenti anche per scambi diretti
    utenti = list(User.objects.filter(annuncio__attivo=True).distinct())
    logger.debug(f"🔍 Trovati {len(utenti)} utenti totali")

    if len(utenti) > 10:
        logger.debug(f"⚡ Limitando a 10 utenti per stabilità massima")
        utenti = utenti[:10]

    scambi_diretti = []

    # Timeout per scambi diretti
    import time
    start_time = time.time()
    timeout_scambi_diretti = 5.0  # 5 secondi max per scambi diretti (ultra-sicuro)

    iterazioni_totali = 0
    max_iterazioni = 1000  # Limite massimo di iterazioni per sicurezza (ridotto)

    for i, utente_a in enumerate(utenti):
        if time.time() - start_time > timeout_scambi_diretti:
            logger.debug(f"⏰ Timeout scambi diretti raggiunto dopo {i} utenti")
            break

        if iterazioni_totali > max_iterazioni:
            logger.debug(f"🛡️ Limite iterazioni raggiunto ({max_iterazioni}) per sicurezza")
            break

        for utente_b in utenti:
            iterazioni_totali += 1
            if utente_a == utente_b:
                continue

            # Check timeout e iterazioni anche nel loop interno
            if time.time() - start_time > timeout_scambi_diretti:
                logger.debug(f"⏰ Timeout scambi diretti raggiunto nel loop interno")
                break

            if iterazioni_totali > max_iterazioni:
                logger.debug(f"🛡️ Limite iterazioni raggiunto nel loop interno")
                break

            # Trova cosa offre A e cosa cerca B
            # Include annunci approved O senza immagine (che non richiedono moderazione)
            offerte_a = Annuncio.objects.filter(
                utente=utente_a, tipo='offro', attivo=True
            ).filter(Q(moderation_status='approved') | Q(immagine='') | Q(immagine__isnull=True))

            richieste_b = Annuncio.objects.filter(
                utente=utente_b, tipo='cerco', attivo=True
            ).filter(Q(moderation_status='approved') | Q(immagine='') | Q(immagine__isnull=True))

            # Trova cosa offre B e cosa cerca A
            offerte_b = Annuncio.objects.filter(
                utente=utente_b, tipo='offro', attivo=True
            ).filter(Q(moderation_status='approved') | Q(immagine='') | Q(immagine__isnull=True))

            richieste_a = Annuncio.objects.filter(
                utente=utente_a, tipo='cerco', attivo=True
            ).filter(Q(moderation_status='approved') | Q(immagine='') | Q(immagine__isnull=True))

            # Calcola distanza geografica tra i due utenti
            distanza_km, categoria_distanza = calcola_distanza_geografica(utente_a, utente_b)

            # Verifica match A→B e B→A con algoritmo avanzato
            for offerta_a in offerte_a:
                for richiesta_b in richieste_b:
                    # Usa algoritmo avanzato per A→B
                    compatible_ab, punteggio_ab, dettagli_ab = oggetti_compatibili_avanzato(offerta_a, richiesta_b, distanza_km)

                    if compatible_ab:
                        # A offre quello che B cerca, ora verifica il contrario
                        for offerta_b in offerte_b:
                            for richiesta_a in richieste_a:
                                # Usa algoritmo avanzato per B→A
                                compatible_ba, punteggio_ba, dettagli_ba = oggetti_compatibili_avanzato(offerta_b, richiesta_a, distanza_km)

                                if compatible_ba:
                                    # Scambio diretto trovato con algoritmo avanzato!
                                    punteggio_totale = (punteggio_ab + punteggio_ba) / 2

                                    scambio = crea_scambio_diretto_avanzato(
                                        utente_a, utente_b,
                                        offerta_a, richiesta_b,
                                        offerta_b, richiesta_a,
                                        distanza_km, punteggio_totale,
                                        dettagli_ab, dettagli_ba
                                    )

                                    # Evita duplicati (A-B è uguale a B-A)
                                    utenti_coppia = tuple(sorted([utente_a.username, utente_b.username]))

                                    # Controlla se questa coppia è già stata aggiunta
                                    gia_presente = any(
                                        tuple(sorted(s['utenti'])) == utenti_coppia
                                        for s in scambi_diretti
                                    )

                                    if not gia_presente:
                                        scambi_diretti.append(scambio)
                                        logger.debug(f"💫 SCAMBIO DIRETTO: user_id={utente_a.id} ↔ user_id={utente_b.id}")
                                        logger.debug(f"   📤 annuncio_id={offerta_a.id} → user_id={utente_b.id}")
                                        logger.debug(f"   📤 annuncio_id={offerta_b.id} → user_id={utente_a.id}")

    logger.debug(f"💫 Trovati {len(scambi_diretti)} scambi diretti")
    return scambi_diretti

def filtra_catene_per_utente(scambi_diretti, catene_lunghe, utente):
    """Filtra le catene di scambio per mostrare solo quelle rilevanti per l'utente specificato"""

    # Ottieni annunci dell'utente (approved o senza immagine)
    annunci_utente = list(Annuncio.objects.filter(
        utente=utente, attivo=True
    ).filter(Q(moderation_status='approved') | Q(immagine='') | Q(immagine__isnull=True)))
    annunci_utente_ids = set(ann.id for ann in annunci_utente)

    logger.debug(f"🔍 Filtraggio per user_id={utente.id}: {len(annunci_utente)} annunci attivi")

    # Se l'utente non ha annunci, non può partecipare a nessuno scambio
    if not annunci_utente_ids:
        logger.debug(f"❌ user_id={utente.id} non ha annunci attivi - nessuno scambio possibile")
        return [], []

    # Filtra scambi diretti
    scambi_diretti_utente = []
    for scambio in scambi_diretti:
        # Controlla se l'utente è coinvolto nel scambio
        utenti_coinvolti = scambio['utenti']
        if utente.username in utenti_coinvolti:
            # Verifica che almeno uno dei suoi annunci sia coinvolto
            annunci_coinvolti_ids = set(item['annuncio'].id for item in scambio['annunci_coinvolti'])
            if annunci_coinvolti_ids.intersection(annunci_utente_ids):
                scambi_diretti_utente.append(scambio)
                logger.debug(f"✅ Scambio diretto incluso: {utenti_coinvolti}")
            else:
                logger.debug(f"❌ Scambio escluso: utente nel nome ma annunci non corrispondono")

    # Filtra catene lunghe
    catene_utente = []
    for catena in catene_lunghe:
        # Controlla se l'utente è nella catena
        utenti_catena = catena['utenti']
        if utente.username in utenti_catena:
            # Verifica che almeno uno dei suoi annunci sia coinvolto
            annunci_coinvolti_ids = set(item['annuncio'].id for item in catena['annunci_coinvolti'])
            if annunci_coinvolti_ids.intersection(annunci_utente_ids):
                catene_utente.append(catena)
                logger.debug(f"✅ Catena lunga inclusa: {len(utenti_catena)} persone")
            else:
                logger.debug(f"❌ Catena esclusa: utente nel nome ma annunci non corrispondono")

    logger.debug(f"📊 Risultati filtrati per user_id={utente.id}:")
    logger.debug(f"   - Scambi diretti: {len(scambi_diretti_utente)}")
    logger.debug(f"   - Catene lunghe: {len(catene_utente)}")

    return scambi_diretti_utente, catene_utente

def crea_scambio_diretto(utente_a, utente_b, offerta_a, richiesta_b, offerta_b, richiesta_a):
    """Crea la struttura dati per uno scambio diretto"""

    # Calcola punteggio qualità degli oggetti
    _, tipo_match_1 = oggetti_compatibili_con_tipo(offerta_a, richiesta_b)
    _, tipo_match_2 = oggetti_compatibili_con_tipo(offerta_b, richiesta_a)

    punteggio_match_1 = {"specifico": 10, "sinonimo": 9, "parziale": 8, "categoria": 6, "generico": 4}.get(tipo_match_1, 0)
    punteggio_match_2 = {"specifico": 10, "sinonimo": 9, "parziale": 8, "categoria": 6, "generico": 4}.get(tipo_match_2, 0)

    # Calcola punteggio distanza geografica
    distanza_km, tipo_distanza = calcola_distanza_geografica(utente_a, utente_b)
    categoria_distanza, bonus_distanza = classifica_distanza(distanza_km)

    # Calcola punteggio finale combinando match oggetti + distanza
    punteggio_oggetti = (punteggio_match_1 + punteggio_match_2) / 2
    punteggio_qualita = (punteggio_oggetti * 0.7) + (bonus_distanza * 0.3)  # 70% oggetti, 30% distanza

    # Se c'è anche un solo match "categoria" o "generico", lo scambio è generico
    ha_match_non_specifici = any(match in ["categoria", "generico"] for match in [tipo_match_1, tipo_match_2])

    if ha_match_non_specifici:
        categoria_qualita = "generica"
    else:
        categoria_qualita = "alta" if punteggio_qualita >= 7 else "generica"

    return {
        'tipo': 'scambio_diretto',
        'utenti': [utente_a.username, utente_b.username],
        'scambi': [
            f"{utente_a.username} dà '{offerta_a.titolo}' a {utente_b.username}",
            f"{utente_b.username} dà '{offerta_b.titolo}' a {utente_a.username}"
        ],
        'annunci_coinvolti': [
            {'utente': utente_a.username, 'annuncio': offerta_a, 'ruolo': 'offre'},
            {'utente': utente_b.username, 'annuncio': richiesta_b, 'ruolo': 'cerca'},
            {'utente': utente_b.username, 'annuncio': offerta_b, 'ruolo': 'offre'},
            {'utente': utente_a.username, 'annuncio': richiesta_a, 'ruolo': 'cerca'}
        ],
        'categoria_qualita': categoria_qualita,
        'punteggio_qualita': punteggio_qualita,
        'tipi_match': [tipo_match_1, tipo_match_2],
        'distanza_km': distanza_km,
        'categoria_distanza': categoria_distanza,
        'tipo_distanza': tipo_distanza
    }

def crea_scambio_diretto_avanzato(utente_a, utente_b, offerta_a, richiesta_b, offerta_b, richiesta_a,
                                distanza_km, punteggio_totale, dettagli_ab, dettagli_ba):
    """Crea la struttura dati per uno scambio diretto con algoritmo avanzato"""

    # Verifica se ci sono match per sola categoria o generici
    _, tipo_match_1 = oggetti_compatibili_con_tipo(offerta_a, richiesta_b)
    _, tipo_match_2 = oggetti_compatibili_con_tipo(offerta_b, richiesta_a)

    ha_match_non_specifici = any(match in ["categoria", "generico"] for match in [tipo_match_1, tipo_match_2])
    ha_sinonimi = any(match == "sinonimo" for match in [tipo_match_1, tipo_match_2])

    if ha_match_non_specifici:
        categoria_qualita = "generica"
    else:
        categoria_qualita = "alta" if punteggio_totale >= 60 else "generica"

    # Raggruppa dettagli per categorie
    dettagli_prezzo = []
    dettagli_metodo = []
    dettagli_distanza = []

    for dettaglio in dettagli_ab + dettagli_ba:
        if "prezzo" in str(dettaglio) or "compatibili" in str(dettaglio) or "non_specificato" in str(dettaglio):
            dettagli_prezzo.append(dettaglio)
        elif "mano" in str(dettaglio) or "spedizione" in str(dettaglio) or "flessibile" in str(dettaglio):
            dettagli_metodo.append(dettaglio)
        elif "distanza" in str(dettaglio) or "km" in str(dettaglio):
            dettagli_distanza.append(dettaglio)

    return {
        'tipo': 'scambio_diretto',
        'utenti': [utente_a.username, utente_b.username],
        'scambi': [
            f"{utente_a.username} dà '{offerta_a.titolo}' a {utente_b.username}",
            f"{utente_b.username} dà '{offerta_b.titolo}' a {utente_a.username}"
        ],
        'annunci_coinvolti': [
            {'utente': utente_a.username, 'annuncio': offerta_a, 'ruolo': 'offre'},
            {'utente': utente_b.username, 'annuncio': richiesta_b, 'ruolo': 'cerca'},
            {'utente': utente_b.username, 'annuncio': offerta_b, 'ruolo': 'offre'},
            {'utente': utente_a.username, 'annuncio': richiesta_a, 'ruolo': 'cerca'}
        ],
        'categoria_qualita': categoria_qualita,
        'punteggio_qualita': punteggio_totale,
        'distanza_km': distanza_km,
        'dettagli_prezzo': dettagli_prezzo,
        'dettagli_metodo': dettagli_metodo,
        'dettagli_distanza': dettagli_distanza,

        # Informazioni aggiuntive sugli oggetti per il display
        'prezzo_offerto_a': offerta_a.prezzo_stimato,
        'prezzo_offerto_b': offerta_b.prezzo_stimato,
        'metodo_a': offerta_a.metodo_scambio,
        'metodo_b': offerta_b.metodo_scambio,
        'distanza_limite_a': offerta_a.distanza_massima_km,
        'distanza_limite_b': offerta_b.distanza_massima_km,
        'usa_sinonimi': ha_sinonimi  # Flag per filtraggio UI
    }

def trova_catene_per_annuncio(annuncio_specifico, max_lunghezza=6):
    """Trova catene che coinvolgono uno specifico annuncio - OTTIMIZZATO"""
    logger.debug(f"\n=== RICERCA OTTIMIZZATA PER annuncio_id={annuncio_specifico.id} ===")

    utente_proprietario = annuncio_specifico.utente
    catene_trovate = []

    # 1. Cerca scambi diretti che coinvolgono questo annuncio
    logger.debug("🔍 Cercando scambi diretti per l'annuncio specifico...")

    utenti = list(User.objects.filter(annuncio__attivo=True).distinct())[:10]  # Limite per performance

    for altro_utente in utenti:
        if altro_utente == utente_proprietario:
            continue

        # Se l'annuncio è "offro", cerca chi cerca qualcosa di compatibile
        if annuncio_specifico.tipo == 'offro':
            richieste_altri = Annuncio.objects.filter(
                utente=altro_utente, tipo='cerco', attivo=True
            ).filter(Q(moderation_status='approved') | Q(immagine='') | Q(immagine__isnull=True))
            for richiesta in richieste_altri:
                if oggetti_compatibili(annuncio_specifico, richiesta):
                    # Controlla se c'è uno scambio di ritorno
                    offerte_altri = Annuncio.objects.filter(
                        utente=altro_utente, tipo='offro', attivo=True
                    ).filter(Q(moderation_status='approved') | Q(immagine='') | Q(immagine__isnull=True))
                    richieste_proprietario = Annuncio.objects.filter(
                        utente=utente_proprietario, tipo='cerco', attivo=True
                    ).filter(Q(moderation_status='approved') | Q(immagine='') | Q(immagine__isnull=True))

                    for offerta_altro in offerte_altri:
                        for richiesta_proprietario in richieste_proprietario:
                            if oggetti_compatibili(offerta_altro, richiesta_proprietario):
                                # Scambio diretto trovato!
                                scambio = crea_scambio_diretto(
                                    utente_proprietario, altro_utente,
                                    annuncio_specifico, richiesta,
                                    offerta_altro, richiesta_proprietario
                                )
                                catene_trovate.append(scambio)
                                logger.debug(f"✅ Scambio diretto: user_id={utente_proprietario.id} ↔ user_id={altro_utente.id}")

        # Se l'annuncio è "cerco", cerca chi offre qualcosa di compatibile
        elif annuncio_specifico.tipo == 'cerco':
            offerte_altri = Annuncio.objects.filter(
                utente=altro_utente, tipo='offro', attivo=True
            ).filter(Q(moderation_status='approved') | Q(immagine='') | Q(immagine__isnull=True))
            for offerta in offerte_altri:
                if oggetti_compatibili(offerta, annuncio_specifico):
                    # Controlla se c'è uno scambio di ritorno
                    offerte_proprietario = Annuncio.objects.filter(
                        utente=utente_proprietario, tipo='offro', attivo=True
                    ).filter(Q(moderation_status='approved') | Q(immagine='') | Q(immagine__isnull=True))
                    richieste_altri = Annuncio.objects.filter(
                        utente=altro_utente, tipo='cerco', attivo=True
                    ).filter(Q(moderation_status='approved') | Q(immagine='') | Q(immagine__isnull=True))

                    for offerta_proprietario in offerte_proprietario:
                        for richiesta_altro in richieste_altri:
                            if oggetti_compatibili(offerta_proprietario, richiesta_altro):
                                # Scambio diretto trovato!
                                scambio = crea_scambio_diretto(
                                    altro_utente, utente_proprietario,
                                    offerta, annuncio_specifico,
                                    offerta_proprietario, richiesta_altro
                                )
                                catene_trovate.append(scambio)
                                logger.debug(f"✅ Scambio diretto: user_id={altro_utente.id} ↔ user_id={utente_proprietario.id}")

    logger.debug(f"=== RICERCA OTTIMIZZATA: Trovati {len(catene_trovate)} scambi per annuncio_id={annuncio_specifico.id} ===")
    return rimuovi_duplicati(catene_trovate)

def trova_catene_scambio(max_lunghezza=6):
    """Trova catene di scambio con classificazione di qualità"""
    logger.debug("\n=== DEBUG: Inizio ricerca catene ===")

    # 1. Prima trova scambi diretti (priorità massima)
    scambi_diretti = trova_scambi_diretti()

    # 2. Poi trova catene lunghe
    catene_lunghe = trova_catene_ricorsive(max_lunghezza)

    # 3. Combina i risultati (scambi diretti hanno priorità)
    tutte_catene = scambi_diretti + catene_lunghe

    logger.debug(f"=== DEBUG: Totale trovato: {len(scambi_diretti)} scambi diretti + {len(catene_lunghe)} catene lunghe ===")
    return rimuovi_duplicati(tutte_catene)

def rimuovi_duplicati(catene):
    """Rimuove duplicati dalle catene basandosi su utenti coinvolti"""
    catene_uniche = []
    combinazioni_viste = set()

    for catena in catene:
        # Crea una chiave univoca basata sugli utenti ordinati
        utenti_ordinati = tuple(sorted(catena['utenti']))

        # Evita duplicati
        if utenti_ordinati not in combinazioni_viste:
            combinazioni_viste.add(utenti_ordinati)
            catene_uniche.append(catena)

    logger.debug(f"🔧 Deduplicazione: {len(catene)} → {len(catene_uniche)} catene uniche")
    return catene_uniche

def trova_catene_ricorsive(max_lunghezza=3):
    """Algoritmo per trovare catene con annunci dettagliati - VERSIONE OTTIMIZZATA"""
    import time

    logger.debug(f"\n=== RICERCA CATENE CON CLASSIFICAZIONE QUALITÀ (MAX {max_lunghezza} UTENTI) ===")

    utenti = list(User.objects.filter(annuncio__attivo=True).distinct())
    logger.debug(f"DEBUG: Trovati {len(utenti)} utenti con annunci attivi")

    # OTTIMIZZAZIONE AVANZATA: Limita ulteriormente per velocità
    if len(utenti) > 8:
        logger.debug(f"⚠️ Troppi utenti ({len(utenti)}), limitando a 8 per stabilità massima")
        # Ordina per numero di annunci attivi (utenti più attivi hanno priorità)
        utenti_con_count = []
        for utente in utenti:
            count_annunci = Annuncio.objects.filter(
                utente=utente, attivo=True
            ).filter(Q(moderation_status='approved') | Q(immagine='') | Q(immagine__isnull=True)).count()
            utenti_con_count.append((utente, count_annunci))

        # Prendi i 8 utenti con più annunci attivi
        utenti_con_count.sort(key=lambda x: x[1], reverse=True)
        utenti = [u[0] for u in utenti_con_count[:8]]
        logger.debug(f"🎯 Selezionati i 8 utenti più attivi")

    catene_trovate = []
    start_time = time.time()
    timeout_per_utente = 1.0  # 1 secondo max per utente (ultra-sicuro)
    timeout_totale = 8.0      # 8 secondi totali (ultra-sicuro per evitare errori)

    iterazioni_ricorsive = 0
    max_iterazioni_ricorsive = 500  # Limite per catene ricorsive (ridotto)

    for i, utente_partenza in enumerate(utenti):
        if time.time() - start_time > timeout_totale:
            logger.debug(f"⏰ Timeout totale raggiunto dopo {i} utenti")
            break

        logger.debug(f"DEBUG: Inizio ricerca da user_id={utente_partenza.id} ({i+1}/{len(utenti)})")

        utente_start_time = time.time()
        try:
            catene = cerca_catene_con_annunci(
                utente_partenza,
                utente_partenza,
                [],
                [],
                utenti,
                max_lunghezza,
                timeout_per_utente,
                utente_start_time
            )
            catene_trovate.extend(catene)
            logger.debug(f"DEBUG: user_id={utente_partenza.id} ha generato {len(catene)} catene")
        except Exception as exc:
            logger.warning(
                'Errore durante ricerca catene user_id=%s error_type=%s',
                utente_partenza.id,
                type(exc).__name__,
            )
            continue

    elapsed = time.time() - start_time
    logger.debug(f"Trovate {len(catene_trovate)} catene complete in {elapsed:.1f} secondi")
    return catene_trovate

def cerca_catene_con_annunci(utente_corrente, utente_partenza, percorso_utenti, percorso_annunci, tutti_utenti, max_lunghezza, timeout_per_utente=None, start_time=None):
    """Ricerca catene includendo gli annunci specifici - VERSIONE OTTIMIZZATA"""
    import time
    catene = []

    # Controllo timeout per utente
    if timeout_per_utente and start_time and (time.time() - start_time > timeout_per_utente):
        logger.debug(f"⏰ Timeout per utente raggiunto")
        return catene

    if len(percorso_utenti) > max_lunghezza:
        return catene
    
    nuovo_percorso = percorso_utenti + [utente_corrente]
    
    if len(nuovo_percorso) >= 3:
        catena_completa = verifica_chiusura_cerchio(
            utente_corrente, 
            utente_partenza, 
            nuovo_percorso, 
            percorso_annunci
        )
        if catena_completa:
            catene.append(catena_completa)
    
    if len(nuovo_percorso) < max_lunghezza:
        offerte_correnti = Annuncio.objects.filter(
            utente=utente_corrente, 
            tipo='offro', 
            attivo=True
        )
        
        logger.debug(f"DEBUG: user_id={utente_corrente.id} ha {len(offerte_correnti)} offerte")
        
        for offerta in offerte_correnti:
            logger.debug(f"DEBUG: Controllo annuncio_id={offerta.id} di user_id={utente_corrente.id}")
            
            for prossimo_utente in tutti_utenti:
                if prossimo_utente not in nuovo_percorso:
                    richieste_prossime = Annuncio.objects.filter(
                        utente=prossimo_utente,
                        tipo='cerco',
                        attivo=True
                    )
                    
                    logger.debug(f"DEBUG: user_id={prossimo_utente.id} ha {len(richieste_prossime)} richieste")
                    
                    for richiesta in richieste_prossime:
                        logger.debug(f"DEBUG: Confronto annuncio_id={offerta.id} con annuncio_id={richiesta.id}")
                        
                        if oggetti_compatibili(offerta, richiesta):
                            logger.debug(f"DEBUG: MATCH TROVATO! annuncio_id={offerta.id} → annuncio_id={richiesta.id}")
                            
                            nuovi_annunci = percorso_annunci + [{
                                'da': utente_corrente,
                                'a': prossimo_utente,
                                'annuncio_offro': offerta,
                                'annuncio_cerco': richiesta
                            }]
                            
                            catene_ricorsive = cerca_catene_con_annunci(
                                prossimo_utente,
                                utente_partenza,
                                nuovo_percorso,
                                nuovi_annunci,
                                tutti_utenti,
                                max_lunghezza,
                                timeout_per_utente,
                                start_time
                            )
                            catene.extend(catene_ricorsive)
                        else:
                            logger.debug(f"DEBUG: NO MATCH tra annuncio_id={offerta.id} e annuncio_id={richiesta.id}")
    
    return catene

def verifica_chiusura_cerchio(utente_corrente, utente_partenza, percorso_utenti, percorso_annunci):
    """Verifica se può chiudere il cerchio e crea la catena completa"""
    logger.debug(f"DEBUG: Verifica chiusura cerchio da user_id={utente_corrente.id} verso user_id={utente_partenza.id}")
    
    offerte_correnti = Annuncio.objects.filter(
        utente=utente_corrente,
        tipo='offro', 
        attivo=True
    )
    
    richieste_partenza = Annuncio.objects.filter(
        utente=utente_partenza,
        tipo='cerco',
        attivo=True
    )
    
    for offerta in offerte_correnti:
        for richiesta in richieste_partenza:
            logger.debug(f"DEBUG: Chiusura? annuncio_id={offerta.id} vs annuncio_id={richiesta.id}")
            if oggetti_compatibili(offerta, richiesta):
                logger.debug(f"DEBUG: CERCHIO CHIUSO! annuncio_id={offerta.id} → annuncio_id={richiesta.id}")
                annunci_completi = percorso_annunci + [{
                    'da': utente_corrente,
                    'a': utente_partenza, 
                    'annuncio_offro': offerta,
                    'annuncio_cerco': richiesta
                }]
                
                return crea_catena_dettagliata(percorso_utenti, annunci_completi)
    
    return None

def crea_catena_dettagliata(percorso_utenti, annunci_scambi):
    """Crea la rappresentazione dettagliata della catena con classificazione qualità"""
    scambi_dettagliati = []
    annunci_coinvolti = []
    punteggio_qualita = 0
    tipi_match = []
    
    for scambio in annunci_scambi:
        _, tipo_match = oggetti_compatibili_con_tipo(scambio['annuncio_offro'], scambio['annuncio_cerco'])
        tipi_match.append(tipo_match)
        
        # Assegna punteggi: specifico=3, sinonimo=2.5, parziale=2.5, categoria=2, generico=1
        if tipo_match == "specifico":
            punteggio_qualita += 3
        elif tipo_match == "sinonimo":
            punteggio_qualita += 2.5
        elif tipo_match == "parziale":
            punteggio_qualita += 2.5
        elif tipo_match == "categoria":
            punteggio_qualita += 2
        elif tipo_match == "generico":
            punteggio_qualita += 1
        
        scambi_dettagliati.extend([
            f"{scambio['da'].username} dà: {scambio['annuncio_offro'].titolo}",
            f"{scambio['a'].username} riceve: {scambio['annuncio_offro'].titolo}"
        ])
        
        annunci_coinvolti.extend([
            {
                'annuncio': scambio['annuncio_offro'],
                'ruolo': 'offre',
                'utente': scambio['da'].username,
                'tipo_match': tipo_match
            },
            {
                'annuncio': scambio['annuncio_cerco'], 
                'ruolo': 'cerca',
                'utente': scambio['a'].username,
                'tipo_match': tipo_match
            }
        ])
    
    # Determina categoria di qualità
    num_scambi = len(annunci_scambi)
    punteggio_medio = punteggio_qualita / num_scambi if num_scambi > 0 else 0

    # Se c'è anche un solo match "categoria" o "generico", la catena è generica
    ha_match_non_specifici = any(match in ["categoria", "generico"] for match in tipi_match)

    # Controlla se ci sono match tramite sinonimi
    ha_sinonimi = any(match == "sinonimo" for match in tipi_match)

    if ha_match_non_specifici:
        categoria_qualita = "generica"
    elif punteggio_medio >= 2.5:
        categoria_qualita = "alta"
    else:
        categoria_qualita = "generica"
    
    return {
        'tipo': f'catena_{len(percorso_utenti)}_persone',
        'utenti': [u.username for u in percorso_utenti],
        'scambi': scambi_dettagliati,
        'annunci_coinvolti': annunci_coinvolti,
        'categoria_qualita': categoria_qualita,
        'punteggio_qualita': punteggio_qualita,
        'tipi_match': tipi_match,
        'usa_sinonimi': ha_sinonimi  # Flag per filtraggio UI
    }

def rimuovi_duplicati(catene):
    """Rimuove catene duplicate"""
    catene_uniche = []
    combinazioni_viste = set()
    
    for catena in catene:
        utenti_ordinati = tuple(sorted(catena['utenti']))
        if utenti_ordinati not in combinazioni_viste:
            combinazioni_viste.add(utenti_ordinati)
            catene_uniche.append(catena)
    
    return catene_uniche

def normalizza_testo(testo):
    """Normalizza il testo per il matching"""
    # Converti in minuscolo
    testo = testo.lower()
    
    # Rimuovi prefissi comuni
    prefissi = ['vendo ', 'offro ', 'cerco ', 'cerca ', 'scambio ']
    for prefisso in prefissi:
        if testo.startswith(prefisso):
            testo = testo[len(prefisso):]
    
    # Rimuovi punteggiatura e caratteri speciali
    testo = re.sub(r'[^\w\s]', ' ', testo)
    
    # Rimuovi spazi multipli
    testo = ' '.join(testo.split())
    
    return testo

@lru_cache(maxsize=20000)
def estrai_parole_chiave(testo):
    """Estrae le parole chiave significative dal testo, preservando termini composti"""
    logger.debug(f"🔧 ESTRAZIONE PAROLE da: '{testo}'")

    # NOVITÀ: Estrai termini composti PRIMA di normalizzare
    from .synonym_matcher import extract_compound_terms
    termini_composti = extract_compound_terms(testo)
    logger.debug(f"🔧 Termini composti trovati: {termini_composti}")

    testo_normalizzato = normalizza_testo(testo)
    logger.debug(f"🔧 Testo normalizzato: '{testo_normalizzato}'")

    # Stop words ridotte (solo le più comuni)
    stop_words = {'di', 'da', 'per', 'con', 'in', 'su', 'a', 'il', 'la', 'lo', 'e', 'o', 'del', 'della'}

    parole_base = set(testo_normalizzato.split())
    logger.debug(f"🔧 Parole base: {parole_base}")

    parole_senza_stop = parole_base - stop_words
    logger.debug(f"🔧 Senza stop words: {parole_senza_stop}")

    # Rimuovi parole troppo corte
    parole_singole = {p for p in parole_senza_stop if len(p) > 2}
    logger.debug(f"🔧 Parole singole (>2 caratteri): {parole_singole}")

    # UNISCI parole singole + termini composti
    parole_finali = parole_singole | termini_composti
    logger.debug(f"🔧 Parole finali (singole + composti): {parole_finali}")

    # Il risultato non deve essere modificato dai chiamanti: renderlo
    # immutabile permette di riutilizzarlo in sicurezza per tutti i confronti
    # che coinvolgono lo stesso titolo.
    return frozenset(parole_finali)

def oggetti_compatibili_con_tipo(annuncio_offerto, annuncio_cercato):
    """Matching avanzato che restituisce anche il tipo di match"""

    # 0. MATCH PER CATEGORIA se cerca_per_categoria è attivo
    # IMPORTANTE: Questo flag può essere SOLO su annunci "cerco", MAI su annunci "offro"
    # Se l'annuncio "cerco" ha il flag cerca_per_categoria=True, accetta SOLO match per categoria
    if hasattr(annuncio_cercato, 'cerca_per_categoria') and annuncio_cercato.cerca_per_categoria:
        # Verifica che annuncio_cercato sia tipo="cerco" (il flag dovrebbe essere solo lì)
        if hasattr(annuncio_cercato, 'tipo') and annuncio_cercato.tipo == 'cerco':
            # Controlla che entrambe le categorie esistano e siano uguali
            # E che annuncio_offerto sia tipo="offro" (non un altro "cerco")
            if (hasattr(annuncio_offerto, 'tipo') and annuncio_offerto.tipo == 'offro' and
                annuncio_offerto.categoria and annuncio_cercato.categoria and
                annuncio_offerto.categoria == annuncio_cercato.categoria):
                return True, "categoria"
            # Se il flag è attivo ma le categorie non matchano, ritorna subito False
            # Non continuare con altri tipi di match (titolo, sinonimi, etc)
            return False, None

    # 1. MATCH SPECIFICO OTTIMIZZATO: Usa solo i titoli per velocità
    testo_offerto = annuncio_offerto.titolo
    testo_cercato = annuncio_cercato.titolo

    parole_offerto = estrai_parole_chiave(testo_offerto)
    parole_cercato = estrai_parole_chiave(testo_cercato)

    # BUG FIX: Se parole_cercato è vuoto (es. titolo troppo corto come "bo"),
    # NON deve matchare con tutto. Richiede almeno una parola chiave valida.
    if not parole_cercato:
        return False, None

    # NUOVA LOGICA: L'offerta deve contenere TUTTE le parole richieste
    # Questo permette ricerche specifiche ("iPhone 12 Pro") o generiche ("telefono")
    parole_mancanti = parole_cercato - parole_offerto

    if not parole_mancanti:  # Tutte le parole richieste sono presenti nell'offerta
        return True, "specifico"

    # 2. MATCH PARZIALE: Alcune parole dell'offerta sono contenute nella ricerca
    for parola_offerta in parole_offerto:
        for parola_cercata in parole_cercato:
            if ((parola_offerta in parola_cercata or parola_cercata in parola_offerta) and
                len(parola_offerta) > 3 and len(parola_cercata) > 3):
                return True, "parziale"

    # 2.5 MATCH CON SINONIMI: Priorità ALTA - Prima della categoria
    # I sinonimi sono match semantici forti, devono avere priorità sulla categoria
    try:
        from .synonym_matcher import check_synonym_match
        compatibile_sinonimo, tipo = check_synonym_match(parole_offerto, parole_cercato)
        if compatibile_sinonimo:
            return True, "sinonimo"  # Marcato come 'sinonimo' per consentire filtraggio
    except Exception as e:
        pass  # Se fallisce, continua con gli altri controlli

    # 3. MATCH PER CATEGORIA: DISABILITATO per match non espliciti
    # (rimosso match categoria automatico - serve flag cerca_per_categoria)

    # 4. MATCH GENERICO: DISABILITATO
    # (rimosso match generico - serve flag cerca_per_categoria)

    return False, None

def verifica_compatibilita_prezzo(annuncio_offerto, annuncio_cercato, tolleranza_percentuale=30):
    """Verifica se i prezzi sono compatibili per uno scambio equo"""
    from .value_bands import bands_for
    offered_bands = bands_for(annuncio_offerto)
    wanted_bands = bands_for(annuncio_cercato)
    if offered_bands and wanted_bands:
        overlap = bool(offered_bands & wanted_bands)
        return overlap, 'fascia_comune' if overlap else 'fasce_diverse'
    prezzo_offerto = annuncio_offerto.prezzo_stimato
    prezzo_cercato = annuncio_cercato.prezzo_stimato

    # Se almeno uno non ha prezzo, consideriamo compatibile
    if not prezzo_offerto or not prezzo_cercato:
        return True, "prezzo_non_specificato"

    # Calcola differenza percentuale
    prezzo_medio = (prezzo_offerto + prezzo_cercato) / 2
    differenza_percentuale = abs(prezzo_offerto - prezzo_cercato) / prezzo_medio * 100

    if differenza_percentuale <= tolleranza_percentuale:
        return True, f"prezzi_compatibili_{differenza_percentuale:.1f}%"

    return False, f"prezzi_incompatibili_{differenza_percentuale:.1f}%"

def verifica_compatibilita_metodo_scambio(annuncio_a, annuncio_b):
    """Verifica se i metodi di scambio sono compatibili tra due annunci"""
    metodo_a = annuncio_a.metodo_scambio
    metodo_b = annuncio_b.metodo_scambio

    # Se almeno uno accetta entrambi i metodi, è sempre compatibile
    if metodo_a == 'entrambi' or metodo_b == 'entrambi':
        return True, "flessibile"

    # Se entrambi vogliono lo stesso metodo specifico
    if metodo_a == metodo_b:
        return True, metodo_a

    # Altrimenti incompatibile
    return False, f"incompatibile_{metodo_a}_vs_{metodo_b}"

def verifica_compatibilita_distanza(annuncio_a, annuncio_b, distanza_km):
    """Verifica se la distanza è accettabile per entrambi gli utenti"""
    # Se almeno uno preferisce solo spedizione, distanza non conta
    if annuncio_a.metodo_scambio == 'spedizione' or annuncio_b.metodo_scambio == 'spedizione':
        return True, "spedizione_disponibile"

    # Controllo distanza massima per entrambi
    limiti = []

    if annuncio_a.distanza_massima_km:
        limiti.append(annuncio_a.distanza_massima_km)

    if annuncio_b.distanza_massima_km:
        limiti.append(annuncio_b.distanza_massima_km)

    # Se nessuno ha specificato limiti, accetta qualsiasi distanza
    if not limiti:
        return True, "distanza_illimitata"

    # Verifica se la distanza reale è accettabile per entrambi
    distanza_massima_accettabile = min(limiti)

    if distanza_km <= distanza_massima_accettabile:
        return True, f"distanza_ok_{distanza_km:.0f}km_limite_{distanza_massima_accettabile}km"

    return False, f"distanza_eccessiva_{distanza_km:.0f}km_limite_{distanza_massima_accettabile}km"

def calcola_punteggio_qualita_avanzato(annuncio_offerto, annuncio_cercato, distanza_km):
    """Calcola punteggio di qualità considerando tutti i nuovi criteri"""
    punteggio = 0
    dettagli = []

    # 1. Compatibilità contenuto (peso: 40%)
    compatible, tipo_match = oggetti_compatibili_con_tipo(annuncio_offerto, annuncio_cercato)
    if compatible:
        if "specifico" in tipo_match:
            punteggio += 40
            dettagli.append("match_specifico")
        elif "generico" in tipo_match:
            punteggio += 25
            dettagli.append("match_generico")

    # 2. Compatibilità prezzo (peso: 25%)
    prezzo_ok, prezzo_dettagli = verifica_compatibilita_prezzo(annuncio_offerto, annuncio_cercato)
    if prezzo_ok:
        if prezzo_dettagli == 'fascia_comune':
            punteggio += 25
        elif "non_specificato" in prezzo_dettagli:
            punteggio += 15  # Bonus minore se prezzo non specificato
        else:
            # Più i prezzi sono simili, più punteggio
            if "compatibili" in prezzo_dettagli:
                percentuale_str = prezzo_dettagli.split('_')[-1].replace('%', '')
                try:
                    differenza = float(percentuale_str)
                    punteggio += max(5, 25 - differenza)  # Da 25 (identici) a 5 (30% differenza)
                except:
                    punteggio += 15
        dettagli.append(prezzo_dettagli)

    # 3. Compatibilità metodo scambio (peso: 15%)
    metodo_ok, metodo_dettagli = verifica_compatibilita_metodo_scambio(annuncio_offerto, annuncio_cercato)
    if metodo_ok:
        if metodo_dettagli == "flessibile":
            punteggio += 15
        else:
            punteggio += 12  # Bonus minore per metodo specifico uguale
        dettagli.append(metodo_dettagli)

    # 4. Compatibilità distanza (peso: 20%)
    distanza_ok, distanza_dettagli = verifica_compatibilita_distanza(
        annuncio_offerto, annuncio_cercato, distanza_km
    )
    if distanza_ok:
        if "stessa_citta" in str(distanza_km):
            punteggio += 20
        elif distanza_km <= 10:
            punteggio += 18
        elif distanza_km <= 30:
            punteggio += 15
        elif distanza_km <= 100:
            punteggio += 10
        else:
            punteggio += 5
        dettagli.append(distanza_dettagli)

    return punteggio, dettagli

def oggetti_compatibili(annuncio_offerto, annuncio_cercato):
    """Wrapper per compatibilità"""
    compatible, _ = oggetti_compatibili_con_tipo(annuncio_offerto, annuncio_cercato)
    return compatible

def oggetti_compatibili_avanzato(annuncio_offerto, annuncio_cercato, distanza_km):
    """Compatibilità avanzata che considera tutti i nuovi criteri"""
    # 1. Prima verifica compatibilità di base (contenuto)
    compatible_base, tipo_match = oggetti_compatibili_con_tipo(annuncio_offerto, annuncio_cercato)
    if not compatible_base:
        return False, 0, ["contenuto_incompatibile"]

    # 2. Prezzo: SEMPRE compatibile (rimosso il controllo)
    # Gli utenti possono accordarsi sul valore dello scambio

    # 3. Verifica metodo scambio
    metodo_ok, _ = verifica_compatibilita_metodo_scambio(annuncio_offerto, annuncio_cercato)
    if not metodo_ok:
        return False, 0, ["metodo_scambio_incompatibile"]

    # 4. Verifica distanza
    distanza_ok, _ = verifica_compatibilita_distanza(annuncio_offerto, annuncio_cercato, distanza_km)
    if not distanza_ok:
        return False, 0, ["distanza_incompatibile"]

    # 5. Calcola punteggio di qualità
    punteggio, dettagli = calcola_punteggio_qualita_avanzato(annuncio_offerto, annuncio_cercato, distanza_km)

    return True, punteggio, dettagli

def calcola_distanza_geografica(utente_a, utente_b):
    """Calcola distanza geografica tra due utenti usando il database città"""
    try:
        profile_a = UserProfile.objects.get(user=utente_a)
        profile_b = UserProfile.objects.get(user=utente_b)

        # Usa il nuovo metodo del profilo
        distanza_km = profile_a.get_distanza_km(profile_b)

        if distanza_km == 0:
            return 0, "stessa_citta"
        elif distanza_km >= 9999:
            return 9999, "posizione_sconosciuta"
        elif distanza_km <= 50:
            return distanza_km, "province_vicine"
        else:
            return distanza_km, "province_lontane"

    except UserProfile.DoesNotExist:
        return 9999, "profilo_mancante"

def calcola_distanza_haversine(lat1, lon1, lat2, lon2):
    """Calcola distanza in km tra due punti usando la formula di Haversine"""
    R = 6371  # Raggio della Terra in km

    lat1_rad = math.radians(lat1)
    lon1_rad = math.radians(lon1)
    lat2_rad = math.radians(lat2)
    lon2_rad = math.radians(lon2)

    dlat = lat2_rad - lat1_rad
    dlon = lon2_rad - lon1_rad

    a = (math.sin(dlat/2)**2 +
         math.cos(lat1_rad) * math.cos(lat2_rad) * math.sin(dlon/2)**2)
    c = 2 * math.asin(math.sqrt(a))

    return R * c

def classifica_distanza(distanza_km):
    """Classifica la distanza geografica"""
    if distanza_km == 0:
        return "locale", 10  # Bonus massimo per stessa città
    elif distanza_km <= 10:
        return "vicinissimo", 9
    elif distanza_km <= 30:
        return "vicino", 7
    elif distanza_km <= 100:
        return "medio", 5
    elif distanza_km <= 300:
        return "lontano", 3
    else:
        return "molto_lontano", 1


# === SISTEMA CALCOLO CICLI SEPARATO ===

import hashlib
import json
from datetime import datetime, timedelta

from django.utils import timezone


def _filtro_annunci_validi_matching(now=None):
    """Annunci utilizzabili nel grafo, escludendo sempre quelli scaduti."""
    current_time = now or timezone.now()
    tre_minuti_fa = current_time - timedelta(minutes=3)
    return (
        Q(attivo=True)
        | Q(
            attivo=False,
            disattivato_at__isnull=False,
            disattivato_at__gte=tre_minuti_fa,
        )
    ) & Q(
        scaduto_at__isnull=True,
        pubblicato_at__gt=Annuncio.cutoff_scadenza(current_time),
    )


class CycleFinder:
    """
    Classe per trovare cicli di scambio usando algoritmo DFS
    Ottimizzata per il sistema di calcolo separato
    SUPPORTA CALCOLO INCREMENTALE: ricalcola solo cicli impattati da modifiche
    """

    def __init__(self):
        self.grafo = {}  # dict: user_id -> [list di user_id con cui può scambiare]
        self.cicli_trovati = []
        self.cicli_hash_set = set()  # Per evitare duplicati
        self._annunci_precaricati = False
        self._offerte_per_utente = {}
        self._richieste_per_utente = {}
        self._offerte_visibili_per_utente = {}
        self._richieste_visibili_per_utente = {}
        self._dettagli_scambio_cache = {}

    def get_annunci_modificati(self, timestamp_ultimo_calcolo):
        """
        Trova gli annunci modificati dall'ultimo calcolo
        Include annunci attivi + disattivati da meno di 3 minuti

        Args:
            timestamp_ultimo_calcolo: DateTime dell'ultimo calcolo completo

        Returns:
            QuerySet di Annuncio modificati
        """
        from .models import Annuncio
        filtro_validi = _filtro_annunci_validi_matching()

        annunci_modificati = Annuncio.objects.filter(
            last_modified__gt=timestamp_ultimo_calcolo
        ).filter(filtro_validi)

        logger.debug(f"[{datetime.now()}] 📋 Trovati {annunci_modificati.count()} annunci modificati dal {timestamp_ultimo_calcolo}")
        return annunci_modificati

    def get_utenti_impattati(self, annunci_modificati):
        """
        Trova tutti gli utenti che potrebbero essere impattati dalle modifiche
        Include:
        - Utenti proprietari degli annunci modificati
        - Utenti che hanno annunci compatibili con quelli modificati

        Args:
            annunci_modificati: QuerySet di annunci modificati

        Returns:
            set di user_id impattati
        """
        utenti_impattati = set()

        # 1. Utenti proprietari degli annunci modificati
        for annuncio in annunci_modificati:
            utenti_impattati.add(annuncio.utente.id)

        # 2. Utenti che potrebbero scambiare con questi annunci
        # (annunci compatibili)
        filtro_validi = _filtro_annunci_validi_matching()

        for annuncio_mod in annunci_modificati:
            annunci_tutti_validi = Annuncio.objects.filter(filtro_validi)
            utenti_tutti = User.objects.filter(annuncio__in=annunci_tutti_validi).distinct()

            for utente in utenti_tutti:
                if utente.id == annuncio_mod.utente.id:
                    continue

                # Controlla se c'è match tra questo utente e l'annuncio modificato
                if self._utente_compatibile_con_annuncio(utente, annuncio_mod):
                    utenti_impattati.add(utente.id)

        logger.debug(f"[{datetime.now()}] 👥 Identificati {len(utenti_impattati)} utenti impattati dalle modifiche")
        return utenti_impattati

    def _utente_compatibile_con_annuncio(self, utente, annuncio):
        """
        Verifica se un utente ha annunci compatibili con l'annuncio dato
        Include annunci disattivati da meno di 3 minuti
        """
        filtro_validi = _filtro_annunci_validi_matching()

        if annuncio.tipo == 'offro':
            # L'annuncio offre qualcosa, cerchiamo chi lo cerca
            richieste_utente = Annuncio.objects.filter(utente=utente, tipo='cerco').filter(filtro_validi)
            for richiesta in richieste_utente:
                compatible, tipo_match = oggetti_compatibili_con_tipo(annuncio, richiesta)
                if compatible and tipo_match in ['specifico', 'parziale']:
                    return True
        else:
            # L'annuncio cerca qualcosa, cerchiamo chi lo offre
            offerte_utente = Annuncio.objects.filter(utente=utente, tipo='offro').filter(filtro_validi)
            for offerta in offerte_utente:
                compatible, tipo_match = oggetti_compatibili_con_tipo(offerta, annuncio)
                if compatible and tipo_match in ['specifico', 'parziale']:
                    return True

        return False

    def invalida_cicli_con_utenti(self, utenti_ids):
        """
        Marca come non validi tutti i cicli che coinvolgono gli utenti specificati

        Args:
            utenti_ids: set/list di user_id impattati

        Returns:
            int: Numero di cicli invalidati
        """
        from .models import CicloScambio
        from django.conf import settings

        count_invalidati = 0

        # Controlla quale database stiamo usando
        is_postgres = 'postgresql' in settings.DATABASES['default']['ENGINE']

        for user_id in utenti_ids:
            if is_postgres:
                # PostgreSQL: usa __contains nativo per JSON
                cicli = CicloScambio.objects.filter(valido=True, users__contains=user_id)
            else:
                # SQLite: usa __icontains come fallback (meno efficiente ma funziona)
                cicli = CicloScambio.objects.filter(valido=True, users__icontains=f'"{user_id}"')

            count = cicli.count()

            if count > 0:
                cicli.update(valido=False)
                count_invalidati += count

        logger.debug(f"[{datetime.now()}] ❌ Invalidati {count_invalidati} cicli impattati")
        return count_invalidati

    def trova_cicli_per_utenti(self, utenti_ids, max_length=6):
        """
        Trova cicli che coinvolgono specifici utenti (per calcolo incrementale)

        Args:
            utenti_ids: set/list di user_id per cui ricalcolare i cicli
            max_length: Lunghezza massima dei cicli

        Returns:
            list: Cicli trovati
        """
        logger.debug(f"[{datetime.now()}] 🔍 Calcolo incrementale per {len(utenti_ids)} utenti...")

        self.cicli_trovati.clear()
        self.cicli_hash_set.clear()

        if not self.grafo:
            logger.debug(f"[{datetime.now()}] ⚠️ Grafo vuoto, costruisco il grafo completo")
            self.costruisci_grafo()

        # Trova cicli che iniziano da ciascuno degli utenti impattati
        for user_id in utenti_ids:
            if user_id in self.grafo:
                self._trova_cicli_da_nodo(user_id, [user_id], max_length)

        logger.debug(f"[{datetime.now()}] ✅ Calcolo incrementale: trovati {len(self.cicli_trovati)} nuovi cicli")
        return self.cicli_trovati

    def costruisci_grafo(self):
        """
        Costruisce il grafo delle compatibilità dagli annunci attivi
        + annunci disattivati da meno di 3 minuti
        """
        logger.debug(f"[{datetime.now()}] 🔨 Costruzione grafo compatibilità (inclusi recenti disattivati)...")

        self.grafo.clear()

        annunci_validi = list(Annuncio.objects.filter(
            _filtro_annunci_validi_matching()
        ).select_related('categoria'))

        offerte_per_utente = defaultdict(list)
        richieste_per_utente = defaultdict(list)
        offerte_visibili_per_utente = defaultdict(list)
        richieste_visibili_per_utente = defaultdict(list)

        for annuncio in annunci_validi:
            if annuncio.tipo == 'offro':
                offerte_per_utente[annuncio.utente_id].append(annuncio)
                if self._annuncio_visibile_nei_dettagli(annuncio):
                    offerte_visibili_per_utente[annuncio.utente_id].append(
                        annuncio
                    )
            elif annuncio.tipo == 'cerco':
                richieste_per_utente[annuncio.utente_id].append(annuncio)
                if self._annuncio_visibile_nei_dettagli(annuncio):
                    richieste_visibili_per_utente[annuncio.utente_id].append(
                        annuncio
                    )

        self._offerte_per_utente = dict(offerte_per_utente)
        self._richieste_per_utente = dict(richieste_per_utente)
        self._offerte_visibili_per_utente = dict(
            offerte_visibili_per_utente
        )
        self._richieste_visibili_per_utente = dict(
            richieste_visibili_per_utente
        )
        self._annunci_precaricati = True
        self._dettagli_scambio_cache.clear()

        utenti_ids = sorted(
            set(offerte_per_utente) | set(richieste_per_utente)
        )

        logger.debug(
            f"[{datetime.now()}] 📊 Annunci validi: {len(annunci_validi)} "
            "(inclusi disattivati <3 min)"
        )

        for utente_a_id in utenti_ids:
            if not offerte_per_utente.get(utente_a_id):
                continue

            self.grafo[utente_a_id] = []

            for utente_b_id in utenti_ids:
                if utente_a_id != utente_b_id:
                    # Verifica se A può scambiare con B
                    if self._c_e_match_tra_utenti(
                        utente_a_id,
                        utente_b_id,
                    ):
                        self.grafo[utente_a_id].append(utente_b_id)

        # Rimuovi nodi senza collegamenti
        self.grafo = {k: v for k, v in self.grafo.items() if v}

        logger.debug(f"[{datetime.now()}] ✅ Grafo costruito: {len(self.grafo)} utenti, "
              f"{sum(len(v) for v in self.grafo.values())} collegamenti")

    def _c_e_match_tra_utenti(self, utente_a, utente_b):
        """
        Verifica se due utenti possono scambiare direttamente.
        Usa solo matching titoli (senza considerare prezzo/distanza) per costruire il grafo.
        Include annunci disattivati da meno di 3 minuti.
        """
        utente_a_id = getattr(utente_a, 'id', utente_a)
        utente_b_id = getattr(utente_b, 'id', utente_b)

        if self._annunci_precaricati:
            offerte_a = self._offerte_per_utente.get(utente_a_id, ())
            richieste_b = self._richieste_per_utente.get(utente_b_id, ())
        else:
            filtro_validi = _filtro_annunci_validi_matching()
            offerte_a = Annuncio.objects.filter(
                utente_id=utente_a_id,
                tipo='offro',
            ).filter(filtro_validi).select_related('categoria')
            richieste_b = Annuncio.objects.filter(
                utente_id=utente_b_id,
                tipo='cerco',
            ).filter(filtro_validi).select_related('categoria')

        for offerta in offerte_a:
            for richiesta in richieste_b:
                # Usa solo compatibilità titoli (non algoritmo avanzato)
                compatible, tipo_match = oggetti_compatibili_con_tipo(offerta, richiesta)

                # Accetta match specifico, parziale, sinonimo o categoria (se flag attivo)
                if compatible and tipo_match in ['specifico', 'parziale', 'sinonimo', 'categoria']:
                    return True

        return False

    @staticmethod
    def _annuncio_visibile_nei_dettagli(annuncio):
        """Replica il filtro DB usato per mostrare annunci moderati."""
        immagine = str(annuncio.immagine) if annuncio.immagine else ''
        return annuncio.moderation_status == 'approved' or not immagine

    def trova_tutti_cicli(self, max_length=6):
        """
        Trova tutti i cicli possibili fino a max_length utenti
        """
        logger.debug(f"[{datetime.now()}] 🔍 Ricerca cicli (max lunghezza: {max_length})...")

        self.cicli_trovati.clear()
        self.cicli_hash_set.clear()

        if not self.grafo:
            logger.debug(f"[{datetime.now()}] ⚠️ Grafo vuoto, nessun ciclo possibile")
            return []

        # Per ogni nodo, cerca cicli che iniziano da quel nodo
        for start_node in self.grafo.keys():
            self._trova_cicli_da_nodo(start_node, [start_node], max_length)

        logger.debug(f"[{datetime.now()}] ✅ Trovati {len(self.cicli_trovati)} cicli unici")
        return self.cicli_trovati

    def trova_scambi_diretti(self):
        """
        Trova tutti gli scambi diretti (lunghezza 2) usando il grafo
        """
        logger.debug(f"[{datetime.now()}] 🔍 Ricerca scambi diretti...")

        scambi_diretti = []
        scambi_hash_set = set()

        if not self.grafo:
            logger.debug(f"[{datetime.now()}] ⚠️ Grafo vuoto, nessuno scambio diretto possibile")
            return []

        # Per ogni coppia di utenti nel grafo
        for user_a in self.grafo.keys():
            for user_b in self.grafo.get(user_a, []):
                # Verifica se è uno scambio bidirezionale (A->B e B->A)
                if user_a in self.grafo.get(user_b, []):
                    # Crea il ciclo di lunghezza 2
                    ciclo = [user_a, user_b]
                    ciclo_normalizzato = self._normalizza_ciclo(ciclo)
                    ciclo_hash = self._hash_ciclo(ciclo_normalizzato)

                    if ciclo_hash not in scambi_hash_set:
                        scambi_hash_set.add(ciclo_hash)

                        dettagli = self._get_dettagli_ciclo(ciclo_normalizzato)
                        scambio_completo = {
                            'users': ciclo_normalizzato,
                            'lunghezza': 2,
                            'dettagli': dettagli,
                            'hash_ciclo': ciclo_hash
                        }
                        scambi_diretti.append(scambio_completo)

        logger.debug(f"[{datetime.now()}] ✅ Trovati {len(scambi_diretti)} scambi diretti unici")
        return scambi_diretti

    def _trova_cicli_da_nodo(self, current_node, path, max_length):
        """
        DFS ricorsivo per trovare cicli da un nodo specifico
        """
        if len(path) > max_length:
            return

        # Se siamo tornati al nodo di partenza e abbiamo almeno 2 utenti (include scambi diretti)
        if len(path) >= 2 and current_node in self.grafo:
            if path[0] in self.grafo[current_node]:
                # Ciclo trovato! Normalizza e aggiungi se unico
                ciclo_normalizzato = self._normalizza_ciclo(path)
                ciclo_hash = self._hash_ciclo(ciclo_normalizzato)

                if ciclo_hash not in self.cicli_hash_set:
                    self.cicli_hash_set.add(ciclo_hash)

                    dettagli = self._get_dettagli_ciclo(ciclo_normalizzato)
                    ciclo_completo = {
                        'users': ciclo_normalizzato,
                        'lunghezza': len(ciclo_normalizzato),
                        'dettagli': dettagli,
                        'hash_ciclo': ciclo_hash
                    }
                    self.cicli_trovati.append(ciclo_completo)
                # NON fare return qui - continua a cercare cicli più lunghi

        # Continua la ricerca
        if current_node in self.grafo:
            for next_node in self.grafo[current_node]:
                if next_node not in path:  # Evita cicli interni
                    self._trova_cicli_da_nodo(next_node, path + [next_node], max_length)

    def _normalizza_ciclo(self, ciclo):
        """
        Normalizza un ciclo per evitare duplicati
        [1,3,7] = [3,7,1] = [7,1,3] tutti diventano [1,3,7]
        """
        if not ciclo:
            return []

        # Trova l'indice dell'elemento minimo
        min_idx = ciclo.index(min(ciclo))

        # Ruota il ciclo per iniziare dall'elemento minimo
        return ciclo[min_idx:] + ciclo[:min_idx]

    def _hash_ciclo(self, ciclo):
        """
        Calcola hash MD5 di un ciclo per identificazione unica
        """
        ciclo_str = ','.join(map(str, sorted(ciclo)))
        return hashlib.md5(ciclo_str.encode()).hexdigest()

    def _get_dettagli_ciclo(self, user_ids):
        """
        Ottiene i dettagli completi del ciclo (oggetti scambiati, etc.)
        """
        dettagli = {
            'scambi': [],
            'oggetti': [],
            'utenti': [],
            'timestamp': datetime.now().isoformat()
        }

        # Costruisci la lista utenti con le informazioni di ogni utente
        for i in range(len(user_ids)):
            user_id = user_ids[i]
            user_da = user_ids[i]
            user_a = user_ids[(i + 1) % len(user_ids)]

            # Trova gli annunci per questo utente
            scambio = self._trova_oggetto_scambiato(user_da, user_a)

            # Determina annuncio offerta e richiesta per questo utente
            offerta_info = None
            richiesta_info = None

            if scambio and scambio.get('oggetti'):
                for obj in scambio['oggetti']:
                    if 'offerto' in obj:
                        offerta_info = obj['offerto']
                    if 'richiesto' in obj:
                        richiesta_info = obj['richiesto']

            dettagli['utenti'].append({
                'user': {'id': user_id},
                'offerta': offerta_info,
                'richiede': richiesta_info
            })

            # Aggiungi scambi come prima
            if scambio:
                dettagli['scambi'].append(scambio)
                dettagli['oggetti'].extend(scambio['oggetti'])

        return dettagli

    def _trova_oggetto_scambiato(self, user_id_da, user_id_a):
        """
        Trova TUTTI gli oggetti che user_da può dare a user_a
        Include categoria solo se flag cerca_per_categoria è attivo
        """
        cache_key = (user_id_da, user_id_a)
        if cache_key in self._dettagli_scambio_cache:
            return self._dettagli_scambio_cache[cache_key]

        if self._annunci_precaricati:
            offerte_da = self._offerte_visibili_per_utente.get(
                user_id_da,
                (),
            )
            richieste_a = self._richieste_visibili_per_utente.get(
                user_id_a,
                (),
            )
        else:
            filtro_validi = _filtro_annunci_validi_matching()
            filtro_moderazione = (
                Q(moderation_status='approved')
                | Q(immagine='')
                | Q(immagine__isnull=True)
            )
            offerte_da = Annuncio.objects.filter(
                utente_id=user_id_da,
                tipo='offro',
            ).filter(filtro_validi).filter(
                filtro_moderazione
            ).select_related('categoria')
            richieste_a = Annuncio.objects.filter(
                utente_id=user_id_a,
                tipo='cerco',
            ).filter(filtro_validi).filter(
                filtro_moderazione
            ).select_related('categoria')

        tutti_oggetti = []

        for offerta in offerte_da:
            for richiesta in richieste_a:
                compatible, tipo_match = oggetti_compatibili_con_tipo(
                    offerta,
                    richiesta,
                )

                if compatible and tipo_match in [
                    'specifico',
                    'sinonimo',
                    'parziale',
                    'categoria',
                ]:
                    tutti_oggetti.append({
                        'offerto': {
                            'id': offerta.id,
                            'titolo': offerta.titolo,
                            'categoria': offerta.categoria.nome,
                        },
                        'richiesto': {
                            'id': richiesta.id,
                            'titolo': richiesta.titolo,
                            'categoria': richiesta.categoria.nome,
                        },
                        'tipo_match': tipo_match,
                    })

        risultato = None
        if tutti_oggetti:
            risultato = {
                'da_user': user_id_da,
                'a_user': user_id_a,
                'oggetti': tutti_oggetti,
            }

        self._dettagli_scambio_cache[cache_key] = risultato
        return risultato


# === FUNZIONI HELPER PER IL CALCOLO CICLI ===

def costruisci_grafo():
    """
    Funzione helper per costruire il grafo (usata dal management command)
    """
    finder = CycleFinder()
    finder.costruisci_grafo()
    return finder.grafo


def get_dettagli_ciclo(user_ids):
    """
    Funzione helper per ottenere dettagli di un ciclo (usata dal management command)
    """
    finder = CycleFinder()
    return finder._get_dettagli_ciclo(user_ids)


# ===== FUNZIONI OTTIMIZZATE CHE USANO CICLI PRE-CALCOLATI =====

def estrai_annunci_ids_dettagli(dettagli):
    """Restituisce tutti gli ID annuncio salvati nelle alternative di un ciclo."""
    annunci_ids = []
    visti = set()

    for scambio in (dettagli or {}).get('scambi', []):
        for oggetto in scambio.get('oggetti', []):
            for ruolo in ('offerto', 'richiesto'):
                annuncio_id = oggetto.get(ruolo, {}).get('id')
                if annuncio_id and annuncio_id not in visti:
                    visti.add(annuncio_id)
                    annunci_ids.append(annuncio_id)

    return annunci_ids


def _categorie_comuni_del_ciclo(ciclo_db, annunci_dict):
    """Categorie che dispongono di una coppia valida su ogni lato del ciclo."""
    categorie_comuni = None
    categorie = {}
    scambi = (ciclo_db.dettagli or {}).get('scambi', [])

    if len(scambi) != ciclo_db.lunghezza:
        return {}

    for scambio in scambi:
        categorie_lato = {}
        for oggetto in scambio.get('oggetti', []):
            try:
                offerta = annunci_dict.get(oggetto['offerto']['id'])
                richiesta = annunci_dict.get(oggetto['richiesto']['id'])
            except (KeyError, TypeError):
                continue

            if (
                not offerta
                or not richiesta
                or not offerta.attivo
                or not richiesta.attivo
                or offerta.is_scaduto
                or richiesta.is_scaduto
                or offerta.categoria_id != richiesta.categoria_id
            ):
                continue

            categorie_lato[offerta.categoria_id] = offerta.categoria

        if not categorie_lato:
            return {}

        if categorie_comuni is None:
            categorie_comuni = set(categorie_lato)
            categorie.update(categorie_lato)
        else:
            categorie_comuni.intersection_update(categorie_lato)
            if not categorie_comuni:
                return {}

    return {
        categoria_id: categorie[categoria_id]
        for categoria_id in categorie_comuni or set()
    }


def get_cicli_precalcolati(
    preferred_announcement_id=None,
    *,
    user_id=None,
    page=None,
    page_size=None,
    focus_cycle_id=None,
    cycle_length=None,
    per_length_limit=None,
    single_category=False,
    quick_filters=None,
):
    """
    Funzione ottimizzata che legge i cicli pre-calcolati dal database invece di fare brute-force.
    Sostituisce le vecchie funzioni trova_scambi_diretti() e trova_catene_scambio().

    Returns:
        dict: {
            'scambi_diretti': [],     # Cicli di lunghezza 2
            'catene': [],            # Cicli di lunghezza 3+
            'totale': int,
            'totale_disponibili': int,
            'totali_per_lunghezza': dict,
            'pagina': Page | None,
            'tempo': float,
        }
    """
    import time
    from django.contrib.auth.models import User
    from .models import Annuncio, CicloScambio

    start_time = time.time()

    logger.debug("📊 Caricando cicli pre-calcolati dal database...")

    # Le pagine personali interrogano soltanto i cicli dell'utente. Le altre
    # chiamate interne mantengono il comportamento globale precedente.
    if user_id is None:
        cicli_queryset = CicloScambio.objects.filter(valido=True).order_by(
            '-calcolato_at', 'id'
        )
    else:
        cicli_queryset = CicloScambio.find_for_user(user_id, limit=None)
        # Le catene nascoste sono una preferenza personale: escludile prima
        # di conteggi, limiti e paginazione, senza alterare il calcolo globale.
        cicli_queryset = cicli_queryset.exclude(
            nascosta_da__utente_id=int(user_id),
        )

    if cycle_length is not None:
        cycle_length = int(cycle_length)
        if cycle_length not in range(2, 7):
            raise ValueError('La lunghezza del ciclo deve essere tra 2 e 6')
        cicli_queryset = cicli_queryset.filter(lunghezza=cycle_length)

    # Il filtro per annuncio deve precedere la paginazione: in questo modo un
    # annuncio non risulta assente soltanto perché i suoi cicli sono in una
    # pagina successiva. Il confronto resta esatto anche con le alternative.
    if preferred_announcement_id is not None:
        preferred_announcement_id = int(preferred_announcement_id)
        matching_cycle_ids = [
            row['id']
            for row in cicli_queryset.values('id', 'dettagli').iterator(
                chunk_size=500
            )
            if preferred_announcement_id
            in estrai_annunci_ids_dettagli(row['dettagli'])
        ]
        cicli_queryset = cicli_queryset.filter(id__in=matching_cycle_ids)

    if single_category and (
        page_size is not None or per_length_limit is not None
    ):
        raise ValueError(
            'La modalità mono-categoria non supporta paginazione o limiti'
        )

    if per_length_limit is not None and page_size is not None:
        raise ValueError(
            'Il limite bilanciato e la paginazione non possono essere usati insieme'
        )

    pagina = None
    totali_per_lunghezza = {length: 0 for length in range(2, 7)}

    if per_length_limit is not None and quick_filters is None:
        from django.db.models import Count, F, Window
        from django.db.models.functions import RowNumber

        per_length_limit = min(max(1, int(per_length_limit)), 100)
        conteggi = (
            cicli_queryset.order_by()
            .values('lunghezza')
            .annotate(totale=Count('id'))
        )
        for row in conteggi:
            if row['lunghezza'] in totali_per_lunghezza:
                totali_per_lunghezza[row['lunghezza']] = row['totale']

        # Una window function limita ogni lunghezza separatamente con una sola
        # query: fino a 20 Line, 20 Triangle, ecc., senza favorire i cicli più
        # corti soltanto perché vengono ordinati per primi.
        cicli_db = list(
            cicli_queryset.annotate(
                posizione_nel_tipo=Window(
                    expression=RowNumber(),
                    partition_by=[F('lunghezza')],
                    order_by=[F('calcolato_at').desc(), F('id').asc()],
                )
            )
            .filter(posizione_nel_tipo__lte=per_length_limit)
            .order_by('lunghezza', '-calcolato_at', 'id')
        )

        # Un ciclo aperto da una notifica resta visibile anche se non rientra
        # nei primi risultati del suo tipo. Sostituisce l'ultimo elemento del
        # gruppo, quindi il tetto massimo non viene superato.
        try:
            focus_cycle_id = int(focus_cycle_id)
        except (TypeError, ValueError):
            focus_cycle_id = None

        if focus_cycle_id is not None:
            focus_cycle = cicli_queryset.filter(id=focus_cycle_id).first()
            loaded_ids = {cycle.id for cycle in cicli_db}
            if (
                focus_cycle is not None
                and focus_cycle.id not in loaded_ids
                and focus_cycle.lunghezza in totali_per_lunghezza
            ):
                same_length_indexes = [
                    index
                    for index, cycle in enumerate(cicli_db)
                    if cycle.lunghezza == focus_cycle.lunghezza
                ]
                if same_length_indexes:
                    cicli_db[same_length_indexes[-1]] = focus_cycle
                else:
                    cicli_db.append(focus_cycle)

        totale_disponibili = sum(totali_per_lunghezza.values())
    elif page_size is not None and quick_filters is None:
        from django.core.paginator import Paginator
        from django.db.models import Count

        page_size = min(max(1, int(page_size)), 200)
        try:
            requested_page = max(1, int(page or 1))
        except (TypeError, ValueError):
            requested_page = 1

        # I link provenienti dalle notifiche possono indicare un ciclo da
        # evidenziare. Se non è stata richiesta una pagina esplicita, apri
        # direttamente quella che contiene il ciclo.
        if focus_cycle_id is not None and page in (None, ''):
            try:
                focus_cycle_id = int(focus_cycle_id)
                ordered_cycle_ids = list(
                    cicli_queryset.values_list('id', flat=True)
                )
                requested_page = (
                    ordered_cycle_ids.index(focus_cycle_id) // page_size
                ) + 1
            except (TypeError, ValueError):
                requested_page = 1

        paginator = Paginator(cicli_queryset, page_size)
        pagina = paginator.get_page(requested_page)
        totale_disponibili = paginator.count
        cicli_db = list(pagina.object_list)

        conteggi = (
            cicli_queryset.order_by()
            .values('lunghezza')
            .annotate(totale=Count('id'))
        )
        for row in conteggi:
            if row['lunghezza'] in totali_per_lunghezza:
                totali_per_lunghezza[row['lunghezza']] = row['totale']
    else:
        cicli_db = list(cicli_queryset)
        totale_disponibili = len(cicli_db)
        for ciclo_db in cicli_db:
            if ciclo_db.lunghezza in totali_per_lunghezza:
                totali_per_lunghezza[ciclo_db.lunghezza] += 1

    # ===== OTTIMIZZAZIONE: PRE-CARICAMENTO ANNUNCI =====
    # Estrai tutti gli ID degli annunci coinvolti nei cicli PRIMA di processarli
    logger.debug("🚀 Pre-caricamento annunci...")
    annunci_ids = set()
    utenti_ids = set()

    for ciclo_db in cicli_db:
        annunci_ids.update(estrai_annunci_ids_dettagli(ciclo_db.dettagli))
        utenti_ids.update(ciclo_db.users)

    logger.debug(f"📦 Trovati {len(annunci_ids)} annunci unici coinvolti nei cicli")

    # Carica TUTTI gli annunci in UNA SOLA QUERY (inclusi inattivi per il filtro)
    # NOTA: Carichiamo anche inattivi perché il filtro successivo li gestisce
    annunci_dict = {
        a.id: a
        for a in Annuncio.objects.filter(id__in=annunci_ids).select_related('categoria')
    }
    utenti_dict = User.objects.in_bulk(utenti_ids)
    logger.debug(f"✅ Pre-caricati {len(annunci_dict)} annunci in memoria (attivi + inattivi per filtro)")
    # ===== FINE OTTIMIZZAZIONE =====

    scambi_diretti = []
    catene_lunghe = []

    # One request may inspect repeated offer/request pairs before displaying
    # its filtered page. Reuse exactly the same compatibility calculation.
    match_type_cache = {} if quick_filters is not None else None
    for ciclo_db in cicli_db:
        try:
            categoria_community = None
            required_category_id = None
            if single_category:
                categorie_possibili = _categorie_comuni_del_ciclo(
                    ciclo_db,
                    annunci_dict,
                )
                if not categorie_possibili:
                    continue
                categoria_community = min(
                    categorie_possibili.values(),
                    key=lambda categoria: (
                        categoria.nome.casefold(),
                        categoria.pk,
                    ),
                )
                required_category_id = categoria_community.pk

            # Passa il dizionario annunci pre-caricati alla funzione di conversione
            ciclo_convertito = converti_ciclo_db_a_view_format(
                ciclo_db,
                annunci_dict,
                utenti_dict=utenti_dict,
                preferred_announcement_id=preferred_announcement_id,
                required_category_id=required_category_id,
                **({'match_type_cache': match_type_cache} if match_type_cache is not None else {}),
            )

            if ciclo_convertito:
                if categoria_community is not None:
                    ciclo_convertito['community_category'] = (
                        categoria_community
                    )
                if ciclo_db.lunghezza == 2:
                    scambi_diretti.append(ciclo_convertito)
                else:
                    catene_lunghe.append(ciclo_convertito)

        except Exception as exc:
            logger.warning(
                'Errore conversione ciclo precalcolato ciclo_id=%s '
                'error_type=%s',
                ciclo_db.id,
                type(exc).__name__,
            )
            continue

    if quick_filters is not None:
        from .chain_display import filter_and_window_chains
        visible, totale_disponibili, totali_per_lunghezza, pagina = filter_and_window_chains(
            scambi_diretti + catene_lunghe,
            filters=quick_filters, user_id=user_id, page=page,
            page_size=page_size, per_length_limit=per_length_limit,
            focus_cycle_id=focus_cycle_id,
        )
        scambi_diretti = [chain for chain in visible if len(chain['utenti']) == 2]
        catene_lunghe = [chain for chain in visible if len(chain['utenti']) > 2]

    elapsed = time.time() - start_time
    totale = len(scambi_diretti) + len(catene_lunghe)

    if single_category:
        totale_disponibili = totale
        cicli_convertiti = scambi_diretti + catene_lunghe
        totali_per_lunghezza = {
            length: sum(
                ciclo['lunghezza'] == length
                for ciclo in cicli_convertiti
            )
            for length in range(2, 7)
        }

    logger.debug(f"✅ Caricati {totale} cicli pre-calcolati in {elapsed:.3f}s ({len(scambi_diretti)} diretti, {len(catene_lunghe)} catene)")

    return {
        'scambi_diretti': scambi_diretti,
        'catene': catene_lunghe,
        'totale': totale,
        'totale_disponibili': totale_disponibili,
        'totali_per_lunghezza': totali_per_lunghezza,
        'pagina': pagina,
        'tempo': elapsed,
    }


def converti_ciclo_db_a_view_format(
    ciclo_db,
    annunci_dict=None,
    utenti_dict=None,
    preferred_announcement_id=None,
    required_category_id=None,
    match_type_cache=None,
):
    """
    Converte un CicloScambio dal database al formato richiesto dalle views.

    Args:
        ciclo_db: Istanza CicloScambio dal database
        annunci_dict: Dizionario {annuncio_id: Annuncio} pre-caricato (ottimizzazione)
        utenti_dict: Dizionario {user_id: User} pre-caricato (ottimizzazione)
        preferred_announcement_id: Annuncio da usare come anteprima, se presente
            tra le alternative del ciclo.
        required_category_id: se valorizzato, usa soltanto coppie in cui
            offerta e richiesta appartengono a questa categoria.

    Returns:
        dict: Ciclo nel formato compatibile con le views esistenti
    """
    from django.contrib.auth.models import User
    from .models import Annuncio

    try:
        # Carica gli utenti del ciclo
        user_ids = ciclo_db.users
        if utenti_dict is None:
            utenti = User.objects.filter(id__in=user_ids)
            utenti_del_ciclo = {u.id: u for u in utenti}
        else:
            utenti_del_ciclo = {
                user_id: utenti_dict[user_id]
                for user_id in user_ids
                if user_id in utenti_dict
            }

        if len(utenti_del_ciclo) != len(user_ids):
            logger.debug(f"⚠️ Alcuni utenti del ciclo {ciclo_db.id} non esistono più")
            return None

        # Crea un dizionario per accesso veloce agli utenti per ID
        utenti_dict_ciclo = utenti_del_ciclo

        # Usa i dettagli già processati dal database
        dettagli = ciclo_db.dettagli

        # Calcola categoria qualità basata sui dettagli
        categoria_qualita = calcola_categoria_qualita_da_dettagli(dettagli)

        # Verifica se il ciclo usa sinonimi o match parziali controllando i tipi di match
        usa_sinonimi = False
        ha_match_parziali = False
        if 'scambi' in dettagli:
            for scambio in dettagli['scambi']:
                oggetti = scambio.get('oggetti', [])
                for oggetto in oggetti:
                    # Verifica se c'è un match tramite sinonimi o parziali ricalcolando
                    try:
                        offerto_id = oggetto.get('offerto', {}).get('id')
                        richiesto_id = oggetto.get('richiesto', {}).get('id')

                        if offerto_id and richiesto_id:
                            # OTTIMIZZAZIONE: Usa dizionario pre-caricato invece di query DB
                            if annunci_dict is not None:
                                offerta_ann = annunci_dict.get(offerto_id)
                                richiesta_ann = annunci_dict.get(richiesto_id)
                            else:
                                offerta_ann = Annuncio.objects.get(id=offerto_id)
                                richiesta_ann = Annuncio.objects.get(id=richiesto_id)

                            if offerta_ann and richiesta_ann:
                                pair_key = (offerto_id, richiesto_id)
                                if match_type_cache is not None and pair_key in match_type_cache:
                                    tipo_match = match_type_cache[pair_key]
                                else:
                                    _, tipo_match = oggetti_compatibili_con_tipo(offerta_ann, richiesta_ann)
                                    if match_type_cache is not None:
                                        match_type_cache[pair_key] = tipo_match
                                if tipo_match == 'sinonimo':
                                    usa_sinonimi = True
                                elif tipo_match == 'parziale':
                                    ha_match_parziali = True
                    except:
                        pass
                if usa_sinonimi and ha_match_parziali:
                    break

        # Costruisci il mapping utente -> offerte/richieste. Ogni lato del ciclo
        # può avere più coppie compatibili: una viene usata come anteprima e le
        # altre restano disponibili per il menu della card.
        user_offers = {}
        user_requests = {}
        user_offer_options = {}
        user_request_options = {}
        scambi_opzioni = []
        annunci_ids = []
        annunci_ids_visti = set()

        def aggiungi_opzione(mapping, user_id, annuncio):
            opzioni = mapping.setdefault(user_id, {})
            opzioni.setdefault(annuncio.id, annuncio)

        def aggiungi_annuncio_id(annuncio_id):
            if annuncio_id not in annunci_ids_visti:
                annunci_ids_visti.add(annuncio_id)
                annunci_ids.append(annuncio_id)

        if 'scambi' in dettagli:
            num_scambi_attesi = len(user_ids)
            scambi_completi = 0

            for scambio in dettagli['scambi']:
                da_user = scambio.get('da_user')
                a_user = scambio.get('a_user')
                coppie_valide = []

                for oggetto in scambio.get('oggetti', []):
                    try:
                        offerto_id = oggetto['offerto']['id']
                        richiesto_id = oggetto['richiesto']['id']

                        if annunci_dict is not None:
                            offerta = annunci_dict.get(offerto_id)
                            richiesta = annunci_dict.get(richiesto_id)
                        else:
                            offerta = Annuncio.objects.select_related('categoria').get(id=offerto_id)
                            richiesta = Annuncio.objects.select_related('categoria').get(id=richiesto_id)

                        if (
                            not offerta
                            or not richiesta
                            or not offerta.attivo
                            or not richiesta.attivo
                            or offerta.is_scaduto
                            or richiesta.is_scaduto
                        ):
                            continue

                        if required_category_id is not None and (
                            offerta.categoria_id != required_category_id
                            or richiesta.categoria_id != required_category_id
                        ):
                            continue

                        coppie_valide.append((offerta, richiesta))
                        aggiungi_opzione(user_offer_options, da_user, offerta)
                        aggiungi_opzione(user_request_options, a_user, richiesta)
                        aggiungi_annuncio_id(offerta.id)
                        aggiungi_annuncio_id(richiesta.id)
                    except (Annuncio.DoesNotExist, KeyError, TypeError):
                        continue

                if coppie_valide:
                    scambi_completi += 1
                    # Mantiene come default l'ultima coppia, cioè il comportamento
                    # precedente. Se l'utente filtra per un annuncio, mostra invece
                    # la coppia esatta che lo contiene.
                    coppia_selezionata = coppie_valide[-1]
                    if preferred_announcement_id:
                        for coppia in coppie_valide:
                            if preferred_announcement_id in (coppia[0].id, coppia[1].id):
                                coppia_selezionata = coppia
                                break

                    user_offers[da_user] = coppia_selezionata[0]
                    user_requests[a_user] = coppia_selezionata[1]
                    scambi_opzioni.append({
                        'da_user': da_user,
                        'a_user': a_user,
                        'da_username': utenti_dict_ciclo[da_user].username,
                        'a_username': utenti_dict_ciclo[a_user].username,
                        'offerte_multiple': len({offerta.id for offerta, _ in coppie_valide}) > 1,
                        'richieste_multiple': len({richiesta.id for _, richiesta in coppie_valide}) > 1,
                        'opzioni': [
                            {
                                'offerta': offerta,
                                'richiesta': richiesta,
                                'selezionata': (
                                    offerta.id == coppia_selezionata[0].id
                                    and richiesta.id == coppia_selezionata[1].id
                                ),
                            }
                            for offerta, richiesta in coppie_valide
                        ],
                    })

            # Se un lato non ha più alcuna coppia attiva, il ciclo è incompleto.
            if scambi_completi < num_scambi_attesi:
                logger.debug(f"⚠️ Ciclo {ciclo_db.id} incompleto: {scambi_completi}/{num_scambi_attesi} scambi validi")
                return None

        # NUOVO: Riordina gli utenti secondo la sequenza di scambio
        # La sequenza corretta è: A offre a B, B offre a C, C offre a A
        # Quindi dobbiamo seguire i link da_user -> a_user
        utenti_ordinati = []
        if 'scambi' in dettagli and dettagli['scambi']:
            # Crea una mappa da_user -> a_user per seguire la catena
            scambi_map = {}
            for scambio in dettagli['scambi']:
                da_user = scambio.get('da_user')
                a_user = scambio.get('a_user')
                if da_user and a_user:
                    scambi_map[da_user] = a_user

            # Parti dal primo utente e segui la catena
            if scambi_map:
                utente_corrente = list(scambi_map.keys())[0]
                visitati = set()

                while utente_corrente not in visitati and utente_corrente in utenti_dict_ciclo:
                    visitati.add(utente_corrente)
                    utenti_ordinati.append({
                        'user': utenti_dict_ciclo[utente_corrente],
                        'offerta': user_offers.get(utente_corrente),
                        'richiede': user_requests.get(utente_corrente),
                        'offerta_opzioni': list(user_offer_options.get(utente_corrente, {}).values()),
                        'richiede_opzioni': list(user_request_options.get(utente_corrente, {}).values()),
                    })

                    # Vai all'utente successivo
                    if utente_corrente in scambi_map:
                        utente_corrente = scambi_map[utente_corrente]
                    else:
                        break

        # Fallback: se non riusciamo a ordinare, usa l'ordine originale
        if not utenti_ordinati:
            utenti_ordinati = []
            for user_id in user_ids:
                if user_id in utenti_dict_ciclo:
                    utenti_ordinati.append({
                        'user': utenti_dict_ciclo[user_id],
                        'offerta': user_offers.get(user_id),
                        'richiede': user_requests.get(user_id),
                        'offerta_opzioni': list(user_offer_options.get(user_id, {}).values()),
                        'richiede_opzioni': list(user_request_options.get(user_id, {}).values()),
                    })

        # Costruisci annunci_coinvolti nell'ordine della sequenza di scambio
        # Ordine: A offre X, B cerca X, B offre Y, C cerca Y, C offre Z, A cerca Z
        annunci_coinvolti = []
        num_utenti = len(utenti_ordinati)

        for i in range(num_utenti):
            utente_corrente = utenti_ordinati[i]
            utente_successivo = utenti_ordinati[(i + 1) % num_utenti]

            # 1. Utente corrente OFFRE qualcosa
            if utente_corrente['offerta']:
                annunci_coinvolti.append({
                    'annuncio': utente_corrente['offerta'],
                    'ruolo': 'offre',
                    'utente': utente_corrente['user'].username
                })

            # 2. Utente successivo CERCA quella cosa
            if utente_successivo['richiede']:
                annunci_coinvolti.append({
                    'annuncio': utente_successivo['richiede'],
                    'ruolo': 'richiede',
                    'utente': utente_successivo['user'].username
                })

        ciclo_output = {
            'utenti': utenti_ordinati,
            'dettagli': dettagli,
            'categoria_qualita': categoria_qualita,
            'punteggio_qualita': dettagli.get('punteggio_qualita', 0),
            'lunghezza': ciclo_db.lunghezza,
            'id_ciclo': str(ciclo_db.id),
            'calcolato_at': ciclo_db.calcolato_at,
            'annunci_coinvolti': annunci_coinvolti,
            'annunci_ids': annunci_ids,
            'scambi_opzioni': scambi_opzioni,
            'richiede_scelta_annunci': any(
                len(scambio['opzioni']) > 1
                for scambio in scambi_opzioni
            ),
            'usa_sinonimi': usa_sinonimi,  # Flag per filtraggio UI
            'ha_match_parziali': ha_match_parziali,  # Flag per filtraggio match esatti
            'da_database': True  # Flag per identificare cicli pre-calcolati
        }

        return ciclo_output

    except Exception as exc:
        logger.warning(
            'Errore conversione ciclo ciclo_id=%s error_type=%s',
            ciclo_db.id,
            type(exc).__name__,
        )
        return None


def calcola_categoria_qualita_da_dettagli(dettagli):
    """
    Determina la categoria di qualità di un ciclo basandosi sui suoi dettagli.

    Args:
        dettagli: Dizionario con i dettagli del ciclo

    Returns:
        str: 'alta' o 'generica'
    """
    # Logica semplificata per determinare la qualità
    # Puoi espandere questa logica secondo le tue esigenze

    if 'score_qualita' in dettagli:
        return 'alta' if dettagli['score_qualita'] > 0.7 else 'generica'

    # Fallback: analizza i match tra annunci
    if 'annunci' in dettagli:
        match_perfetti = 0
        totale_match = 0

        for annuncio_info in dettagli['annunci']:
            if 'compatibilita_score' in annuncio_info:
                totale_match += 1
                if annuncio_info['compatibilita_score'] > 0.8:
                    match_perfetti += 1

        if totale_match > 0:
            percentuale_perfetti = match_perfetti / totale_match
            return 'alta' if percentuale_perfetti > 0.6 else 'generica'

    # Default
    return 'generica'


def trova_scambi_diretti_ottimizzato():
    """
    Versione ottimizzata che sostituisce trova_scambi_diretti().
    Legge solo i cicli di lunghezza 2 dal database.
    """
    risultato = get_cicli_precalcolati()
    return risultato['scambi_diretti']


def calcola_qualita_ciclo(ciclo, return_tipo_match=False):
    """
    Calcola la qualità di un ciclo pre-calcolato dal database.

    Args:
        ciclo: Ciclo in formato dict dalla funzione converti_ciclo_db_a_view_format
        return_tipo_match: Se True, restituisce anche se ha match solo per categoria

    Returns:
        int o tuple: Punteggio qualità del ciclo, oppure (punteggio, ha_solo_categoria)
    """
    if not ciclo.get('utenti'):
        return (0, True) if return_tipo_match else 0

    punteggio_totale = 0
    num_scambi = 0
    ha_match_titoli = True  # Assume True inizialmente, diventa False se trova match generici

    utenti = ciclo['utenti']
    num_utenti = len(utenti)

    # Calcola la qualità per ogni scambio nel ciclo
    # L'utente i offre qualcosa all'utente (i+1) % num_utenti
    for i in range(num_utenti):
        utente_corrente = utenti[i]
        utente_successivo = utenti[(i + 1) % num_utenti]

        # L'offerta dell'utente corrente deve matchare con la richiesta dell'utente successivo
        if not utente_corrente.get('offerta') or not utente_successivo.get('richiede'):
            continue

        offerta = utente_corrente['offerta']
        richiesta = utente_successivo['richiede']

        # Usa la funzione avanzata per calcolare qualità
        try:
            compatible, punteggio, _ = oggetti_compatibili_avanzato(offerta, richiesta, distanza_km=50)
            if compatible:
                punteggio_totale += punteggio

            # Verifica il tipo di match
            _, tipo_match = oggetti_compatibili_con_tipo(offerta, richiesta)
            # Se anche solo UNO scambio è 'categoria' o 'generico', l'intera catena è generica
            if tipo_match in ['categoria', 'generico']:
                ha_match_titoli = False

            num_scambi += 1
        except:
            # Se fallisce, salta questo scambio
            continue

    # Media dei punteggi degli scambi nel ciclo
    punteggio = punteggio_totale // max(1, num_scambi) if num_scambi > 0 else 0

    if return_tipo_match:
        return punteggio, ha_match_titoli
    return punteggio


def trova_catene_scambio_ottimizzato(max_lunghezza=6, solo_alta_qualita=True, soglia_qualita=20):
    """
    Versione ottimizzata che sostituisce trova_catene_scambio().
    Legge i cicli pre-calcolati dal database e filtra per lunghezza e qualità.

    Args:
        max_lunghezza: Lunghezza massima delle catene da restituire
        solo_alta_qualita: Se True, mostra solo catene con parole in comune (≥soglia_qualita)
        soglia_qualita: Punteggio minimo per considerare una catena di alta qualità (default: 20)
    """
    risultato = get_cicli_precalcolati()
    catene = risultato['catene']

    # Filtra per lunghezza se specificata
    if max_lunghezza:
        catene = [
            catena for catena in catene
            if catena['lunghezza'] <= max_lunghezza
        ]

    # Filtra per qualità se richiesto
    if solo_alta_qualita:
        catene_alta_qualita = []
        for catena in catene:
            qualita = calcola_qualita_ciclo(catena)
            if qualita >= soglia_qualita:
                # Aggiorna il punteggio nel ciclo per uso successivo
                catena['punteggio_qualita'] = qualita
                catene_alta_qualita.append(catena)
        return catene_alta_qualita

    return catene


def filtra_catene_per_utente_ottimizzato(scambi_diretti, catene, utente):
    """
    Versione ottimizzata di filtra_catene_per_utente che lavora sui cicli pre-calcolati.
    """
    scambi_diretti_utente = []
    catene_lunghe_utente = []

    # Filtra scambi diretti per utente
    for scambio in scambi_diretti:
        if any(u['user'].id == utente.id for u in scambio['utenti']):
            scambi_diretti_utente.append(scambio)

    # Filtra catene lunghe per utente
    for catena in catene:
        if any(u['user'].id == utente.id for u in catena['utenti']):
            catene_lunghe_utente.append(catena)

    logger.debug(f"🎯 Filtrato per user_id={utente.id}: {len(scambi_diretti_utente)} scambi diretti, {len(catene_lunghe_utente)} catene")

    return scambi_diretti_utente, catene_lunghe_utente


def trova_catene_per_annuncio_ottimizzato(annuncio, max_lunghezza=6, includi_generiche=True):
    """
    Versione ottimizzata che trova cicli pre-calcolati contenenti un annuncio specifico.
    Sostituisce trova_catene_per_annuncio() per evitare brute-force.

    Args:
        annuncio: Istanza Annuncio per cui cercare catene
        max_lunghezza: Lunghezza massima delle catene
        includi_generiche: Se True, include anche catene generiche (punteggio < 20)

    Returns:
        list: Cicli che coinvolgono l'annuncio specificato
    """
    import time
    start_time = time.time()

    logger.debug(f"🔍 Ricerca ottimizzata per annuncio_id={annuncio.id}")

    # Carica tutti i cicli pre-calcolati
    risultato = get_cicli_precalcolati()
    tutti_cicli = risultato['scambi_diretti'] + risultato['catene']

    cicli_per_annuncio = []

    for ciclo in tutti_cicli:
        # Controlla se l'utente dell'annuncio è nel ciclo
        if any(u['user'].id == annuncio.utente.id for u in ciclo['utenti']):
            # Verifica se l'annuncio è tra quelli del ciclo analizzando i dettagli
            if controlla_annuncio_in_ciclo(annuncio, ciclo):
                if max_lunghezza is None or ciclo['lunghezza'] <= max_lunghezza:
                    # Filtra per qualità se richiesto
                    if not includi_generiche:
                        qualita = calcola_qualita_ciclo(ciclo)
                        if qualita < 20:
                            continue  # Salta catene generiche
                        ciclo['punteggio_qualita'] = qualita

                    cicli_per_annuncio.append(ciclo)

    elapsed = time.time() - start_time
    logger.debug(f"✅ Trovati {len(cicli_per_annuncio)} cicli per annuncio in {elapsed:.3f}s")

    return cicli_per_annuncio


def controlla_annuncio_in_ciclo(annuncio, ciclo):
    """
    Controlla se un annuncio specifico è coinvolto in un ciclo pre-calcolato.

    Args:
        annuncio: Istanza Annuncio da cercare
        ciclo: Ciclo convertito dal database

    Returns:
        bool: True se l'annuncio è coinvolto nel ciclo
    """
    try:
        # Controlla nei dettagli del ciclo se c'è riferimento all'annuncio
        dettagli = ciclo.get('dettagli', {})

        # Cerca nelle informazioni degli annunci nel ciclo
        if 'annunci' in dettagli:
            for annuncio_info in dettagli['annunci']:
                if annuncio_info.get('id') == annuncio.id:
                    return True

        # Fallback: se l'utente è nel ciclo e ha lo stesso tipo/categoria dell'annuncio
        if any(u['user'].id == annuncio.utente.id for u in ciclo['utenti']):
            # Controllo semplificato basato sulla presenza dell'utente
            # In futuro si può migliorare analizzando meglio i dettagli
            return True

        return False

    except Exception as exc:
        logger.warning(
            'Errore controllo annuncio_id=%s nel ciclo error_type=%s',
            annuncio.id,
            type(exc).__name__,
        )
        # In caso di errore, assume che l'annuncio sia coinvolto se l'utente è presente
        return any(u['user'].id == annuncio.utente.id for u in ciclo['utenti'])
