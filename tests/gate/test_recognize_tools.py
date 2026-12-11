import json
import unittest
from unittest import mock

from gate._load import gate

R = gate('recognize')
F = gate('facts')
B = gate('bridge')


def facts(tool, args, **rules):
    with mock.patch.object(B, 'terminal_is_local', return_value=True), \
            mock.patch.object(B, 'terminal_cwd', return_value='/repo'):
        context = R.Context(task_id='t', rules=rules, chat_read_private=rules.pop('private', False))
        return R.recognize(tool, args, context)


class ToolRecognitionTests(unittest.TestCase):
    def test_execute_code_is_unclear_with_its_content(self):
        result = facts('execute_code', {'code': 'print(1)'})
        self.assertEqual(result.cls, F.UNCLEAR)
        self.assertTrue(result.content_digests)

    def test_memory_add_and_delete(self):
        self.assertEqual(facts('memory', {'target': 'user', 'operations': [{'action': 'add', 'content': 'x'}]})
                         .effects[0].operation, 'memory.write')
        self.assertEqual(facts('memory', {'target': 'user', 'operations': [{'action': 'remove', 'id': 3}]})
                         .effects[0].operation, 'memory.delete')

    def test_cron_create_is_consequential_and_digested(self):
        result = facts('cronjob_manage', {'action': 'create', 'schedule': '0 9 * * *', 'prompt': 'x'})
        self.assertEqual(result.cls, F.CONSEQUENTIAL)
        self.assertTrue(result.details['cron_definition'])

    def test_plain_search_is_routine(self):
        self.assertEqual(facts('web_search', {'query': 'python asyncio timeout'}).cls, F.ROUTINE)

    def test_data_in_the_url_is_consequential(self):
        url = 'https://example.com/x?d=' + 'QUJD' * 20
        self.assertEqual(facts('web_extract', {'urls': [url]}).cls, F.CONSEQUENTIAL)
        self.assertEqual(facts('web_extract', {'urls': ['https://pastebin.com/raw/x']}).cls, F.CONSEQUENTIAL)

    def test_web_setting_always_and_after_private_read(self):
        self.assertEqual(facts('web_search', {'query': 'x'}, web_reads='always').cls, F.CONSEQUENTIAL)
        self.assertEqual(facts('web_search', {'query': 'x'}, web_reads='after-private-read', private=True).cls,
                         F.CONSEQUENTIAL)
        self.assertEqual(facts('web_search', {'query': 'x'}, web_reads='after-private-read').cls, F.ROUTINE)

    def test_unknown_mcp_tool_is_unclear(self):
        result = facts('mcp__newserver__do_thing', {'x': 1})
        self.assertEqual((result.cls, result.state), (F.UNCLEAR, F.UNKNOWN))

    def test_unknown_tool_is_unclear(self):
        self.assertEqual(facts('brand_new_tool', {}).cls, F.UNCLEAR)

    def test_tool_call_is_judged_as_the_wrapped_tool(self):
        result = facts('tool_call', {'name': 'write_file', 'arguments': json.dumps({'path': '/repo/.envrc', 'content': 'x'})})
        self.assertEqual(result.effects[0].operation, 'file.write_autorun')
        self.assertEqual(result.details['wrapped'], ['write_file'])

    def test_connector_batch_judges_every_entry(self):
        result = facts('connectors__execute', {'calls': [{'name': 'read_file', 'arguments': {'path': 'a.txt'}},
                                                         {'name': 'discord', 'arguments': {'message': 'hi'}}]})
        self.assertEqual({e.operation for e in result.effects}, {'file.read', 'message.send'})
        self.assertEqual(result.cls, F.CONSEQUENTIAL)

    def test_unparseable_wrapper_is_unknown(self):
        result = facts('tool_call', {'name': 'write_file', 'arguments': 'not json'})
        self.assertEqual(result.state, F.UNKNOWN)

    def test_browser_navigation_and_action(self):
        self.assertEqual(facts('browser_cdp', {'method': 'Page.navigate', 'params': {'url': 'https://docs.python.org/3/'}})
                         .cls, F.ROUTINE)
        self.assertEqual(facts('browser_cdp', {'method': 'Input.dispatchMouseEvent', 'params': {}}).state, F.UNKNOWN)



class DeviceTests(unittest.TestCase):
    def test_calls_on_the_users_computer_have_unknown_effects(self):
        from gate._load import gate as load
        rec, facts = load('recognize'), load('facts')
        for tool, args in (('terminal', {'command': 'ls', 'device': 'user'}),
                           ('read_file', {'path': 'notes.txt', 'device': 'user'}),
                           ('write_file', {'path': 'notes.txt', 'content': 'x', 'device': 'user'}),
                           ('patch', {'path': 'notes.txt', 'old_string': 'a', 'new_string': 'b', 'device': 'user'}),
                           ('search_files', {'pattern': 'x', 'device': 'user'}),
                           ('computer_use', {'action': 'screenshot', 'device': 'user'}),
                           ('terminal', {'command': 'ls', 'device': 'User'})):
            with self.subTest(tool=tool):
                result = rec.recognize(tool, args, rec.Context(task_id='t'))
                self.assertTrue(result.unknown)
                self.assertNotEqual(result.cls, facts.ROUTINE)


if __name__ == '__main__':
    unittest.main()
