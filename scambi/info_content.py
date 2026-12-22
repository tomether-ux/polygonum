"""One source for mobile and desktop FAQ content."""
from django.urls import reverse

from .models import Annuncio, UserProfile


def faq_sections():
    def item(question, answer, link=None, label=None):
        return {'question': question, 'answer': answer, 'url': reverse(link) if link else '', 'label': label or ''}

    return [
        {'title': 'Catene e scambi', 'questions': [
            item('Cosa sono le catene di scambio?', 'Una catena collega da due a sei partecipanti. Per esempio, tu offri una chitarra a Luca, Luca offre un libro a Giulia e Giulia ti dà i vinili che cerchi. Tutti offrono e ricevono un oggetto, anche senza uno scambio diretto.', 'guida_catene_scambio', 'Leggi la guida alle catene'),
            item('Quando vengono ricalcolate le catene?', 'Il sistema controlla ogni cinque minuti se è necessario aggiornare le catene. Una pubblicazione o una modifica rilevante richiede un nuovo calcolo; in assenza di modifiche il calcolo avviene periodicamente. Quando il calcolo è terminato, premi Aggiorna nella pagina Catene per consultare i risultati. Non è previsto un tempo di attesa fisso né è garantito che ci siano corrispondenze.'),
            item('Quali criteri usa il matching?', 'Il sistema confronta soprattutto le parole chiave dei titoli Offro e Cerco. Riconosce corrispondenze specifiche, parziali e sinonimi; se una richiesta è impostata per categoria, considera gli oggetti di quella categoria. Descrizione, stato e modalità di consegna aiutano i partecipanti a valutare lo scambio.', 'come_funziona', 'Come funziona il matching'),
            item('Che differenza c’è tra Catene e Community?', 'Le catene tradizionali possono coinvolgere categorie diverse. Community mostra solo le catene in cui tutti gli annunci coinvolti appartengono alla stessa categoria.'),
            item('Cosa significa «Alla pari»?', 'Tutti gli oggetti effettivamente scambiati condividono almeno una fascia di valore. Non devono avere esattamente lo stesso valore; eventuali conguagli si concordano tra i partecipanti.', 'guida_valore', 'Consulta le fasce di valore'),
            item('Come funziona «Mi interessa»?', 'Esprimi interesse per una proposta, scegliendo gli oggetti compatibili se ci sono alternative. Quando tutti sono interessati, si apre la chat di gruppo. In Le mie catene puoi ritirare l’interesse prima della conclusione: dopo la conferma la proposta viene annullata per tutti, gli altri sono avvisati e la chat esistente resta accessibile.'),
            item('Qual è la differenza tra Salva e Nascondi?', 'Salva aggiunge la catena ai tuoi Preferiti senza comunicare interesse. Nascondi la rimuove soltanto dai tuoi risultati; puoi recuperarla da Le mie catene, nella scheda Nascoste.'),
            item('Quando posso lasciare una valutazione?', 'Quando tutti i partecipanti confermano che lo scambio è avvenuto, ciascuno può valutare gli altri da 1 a 5 per descrizione dell’oggetto, facilità di comunicazione e velocità nella risposta.'),
        ]},
        {'title': 'Annunci', 'questions': [
            item('Quanti annunci posso pubblicare?', f'L’account gratuito consente fino a {UserProfile.MAX_ANNUNCI_ATTIVI_PER_TIPO} annunci Offro e {UserProfile.MAX_ANNUNCI_ATTIVI_PER_TIPO} Cerco attivi. Nella pagina Pubblica annuncio puoi controllare quanti ne restano disponibili.'),
            item('Come pubblico un annuncio?', 'Scegli Offro o Cerco, indica un titolo, una categoria e una fascia di valore. La foto è obbligatoria per un nuovo Offro e facoltativa per Cerco. Se cerchi qualsiasi oggetto di una categoria puoi usare l’opzione dedicata.', 'guida_annunci', 'Leggi i consigli per pubblicare'),
            item('Posso modificare un annuncio pubblicato?', f'Sì. Vai su I miei annunci e seleziona Modifica. Ogni annuncio può essere modificato fino a {Annuncio.MAX_MODIFICHE} volte. Raggiunto il limite, per modificarlo ancora occorre pubblicare un nuovo annuncio. Se sostituisci la foto, la nuova immagine verrà moderata.'),
            item('Come disattivo, elimino o ripubblico un annuncio?', f'In I miei annunci puoi disattivare un annuncio senza eliminarlo oppure eliminarlo definitivamente dopo conferma. La pubblicazione dura {Annuncio.DURATA_PUBBLICAZIONE_GIORNI} giorni; un annuncio scaduto può essere ripubblicato per un nuovo periodo, se rispetta i requisiti e il limite degli annunci attivi.'),
            item('Perché il mio annuncio è in moderazione?', 'Le foto sono controllate prima di essere mostrate. In attesa dell’approvazione compare il placeholder della categoria; se l’annuncio viene rifiutato, è disattivato. Il primo strike comporta un avviso, il secondo una sospensione di sette giorni e il terzo il blocco dell’account.', 'sistema_moderazione', 'Come funziona la moderazione'),
        ]},
        {'title': 'Account e sicurezza', 'questions': [
            item('Polygonum è gratuito?', 'Al momento il piano disponibile è gratuito e non è possibile acquistare un piano Premium.'),
            item('Come posso scambiare in sicurezza?', 'Gli scambi avvengono tra privati. Verifica gli oggetti, concorda modalità e condizioni con gli altri partecipanti, scegli luoghi pubblici per gli incontri e non condividere dati sensibili. Non confermare lo scambio prima di averlo effettivamente concluso.', 'consigli_scambi_sicuri', 'Leggi i consigli per scambi sicuri'),
            item('Come segnalo un problema?', 'Scrivi al contatto indicato nella pagina Contatti, allegando se possibile il link all’annuncio e informazioni utili a capire il problema.', 'contatti', 'Vai ai Contatti'),
        ]},
    ]
