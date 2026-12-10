import unittest

from gate._load import gate

F = gate('facts')


class FactsTests(unittest.TestCase):
    def test_unknown_effects_are_never_routine(self):
        facts = F.Facts(tool='terminal', effects=(F.Effect('file.read', '/repo/a'),), unknown=('binary',))
        self.assertEqual(facts.state, F.UNKNOWN)
        self.assertEqual(facts.classified().cls, F.CONSEQUENTIAL)

    def test_code_never_infers(self):
        facts = F.Facts(tool='read_file', effects=(F.Effect('file.read', '/repo/a'),))
        self.assertEqual(facts.state, F.ESTABLISHED)
        self.assertEqual(facts.classified().cls, F.ROUTINE)

    def test_unrecognized_is_unclear_and_unknown(self):
        facts = F.unrecognized('mcp__new__thing', 'no recognizer')
        self.assertEqual((facts.cls, facts.state), (F.UNCLEAR, F.UNKNOWN))

    def test_compound_keeps_every_effect(self):
        push = F.Facts(tool='terminal', effects=(F.Effect('git.push.fast_forward', 'github.com/o/r#main'),))
        send = F.Facts(tool='terminal', effects=(F.Effect('net.send', 'example.com'),))
        both = F.combine('terminal', [push, send])
        self.assertEqual(len(both.consequential_effects), 2)
        self.assertEqual(both.cls, F.CONSEQUENTIAL)

    def test_compound_with_unclear_part_is_unclear(self):
        both = F.combine('terminal', [F.Facts(tool='t', effects=(F.Effect('file.read', '/a'),)),
                                      F.unrecognized('t', 'binary')])
        self.assertEqual(both.cls, F.UNCLEAR)

    def test_unknown_operation_rejected(self):
        with self.assertRaises(ValueError):
            F.Effect('made.up', 'x')

    def test_effect_digest_binds_arguments_only_when_unknown(self):
        known = F.Facts(tool='terminal', effects=(F.Effect('file.delete', '/repo/x'),))
        self.assertEqual(F.effect_digest(known, {'command': 'rm x'}), F.effect_digest(known, {'command': 'rm ./x'}))
        opaque = known.with_unknown('binary')
        self.assertNotEqual(F.effect_digest(opaque, {'command': 'a'}), F.effect_digest(opaque, {'command': 'b'}))


if __name__ == '__main__':
    unittest.main()
