"""Model selections advertised to the signed-in workbench and its login page."""

from datetime import datetime, timezone
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from reproproof.api.workspace_routes import catalog, current_models, login_page
from reproproof.auth.access import Access, bound, provider_for
from reproproof.auth.sessions import Sessions


class WorkbenchModelSelectionTests(unittest.TestCase):
    def check_views(self, login_type, source, effective, disabled):
        model_id = 'trial-model'
        access = Access('user', login_type, source, model_id, 'test-session')
        workspace = SimpleNamespace(sources=[], cases=[])
        request = SimpleNamespace(state=SimpleNamespace(access=access))
        expected_id = '离线' if effective == 'offline' else model_id
        expected = {'provider': effective, 'id': expected_id}
        row = dict(user_id=1, kind=login_type, phone=None, user_created=None,
                   principal_created=datetime.now(timezone.utc))
        with patch.dict('os.environ', {'REPROPROOF_NO_LOCAL_MODELS': '1' if disabled else '0'}), bound(access):
            self.assertEqual(provider_for('auto'), effective)
            self.assertEqual(Sessions(lambda: None).profile(access, row)['model'], expected)
            advertised = current_models(request)
            self.assertEqual(advertised['defaultModel'], expected_id)
            self.assertEqual(advertised['models'][0]['provider'], effective)
            data = json.loads(catalog(workspace).body)
            self.assertEqual(data['session_model'], expected)
            self.assertEqual(data['deepseek_available'], source == 'deepseek')
            self.assertEqual(data['local_models_disabled'], disabled)
            tab = 'key' if disabled else 'phone'
            self.assertIn(f'data-default-login="{tab}"', login_page().body.decode())

    def test_local_disabled_session_choice(self):
        self.check_views('phone', 'local', 'offline', True)
        self.check_views('api_key', 'deepseek', 'deepseek', True)

    def test_normal_session_choice(self):
        self.check_views('phone', 'local', 'local', False)
        self.check_views('api_key', 'deepseek', 'deepseek', False)
