from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from django.test import SimpleTestCase

from . import synonym_matcher


class SynonymInitializationTests(SimpleTestCase):
    def test_missing_corpus_downloads_the_current_italian_dataset_once(self):
        wordnet = SimpleNamespace(synsets=Mock(side_effect=[LookupError(), ['libro']]))
        with (
            patch.multiple(synonym_matcher, _WORDNET_INITIALIZED=False, _WORDNET_AVAILABLE=False),
            patch('nltk.corpus.wordnet', wordnet),
            patch.object(synonym_matcher.nltk, 'download') as download,
        ):
            self.assertTrue(synonym_matcher.initialize_wordnet())
            self.assertTrue(synonym_matcher.initialize_wordnet())
        self.assertEqual(download.call_args_list, [
            call('wordnet', quiet=True, raise_on_error=True),
            call('omw-2.0', quiet=True, raise_on_error=True),
        ])
