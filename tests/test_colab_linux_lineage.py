"""Colab Linux runtime additions and CLI delta preserve exact 95f9bdf source identities."""
import ast
from copy import deepcopy
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import colab_linux_lineage as lineage
from paused_expiry_lineage import fingerprint


class ColabLinuxLineageTests(unittest.TestCase):
    def current_runtime(self):
        runtime = lineage.ROOT / 'src/adaptive_inference'
        return {path.relative_to(runtime).as_posix(): path.read_bytes()
                for path in runtime.rglob('*.py')}

    def test_exact_predecessors_additions_and_preserved_manifests_remain_unchanged(self):
        rows = lineage.record()
        self.assertEqual(rows['predecessor_revision'], '95f9bdfe6db1351ebd05a6f1a8dac421892312a7')
        self.assertEqual(set(rows['files']), {
            'src/adaptive_inference/cli.py',
            'tests/continuation_timeout_lineage.py',
        })
        for relative, row in rows['files'].items():
            with self.subTest(relative=relative):
                data = (lineage.ROOT / relative).read_bytes()
                before = lineage.retained(relative, row, lineage.ROOT)
                self.assertEqual(hashlib.sha256(data).hexdigest(), row['successor_sha256'])
                self.assertEqual(fingerprint(ast.parse(data)), row['successor_ast_sha256'])
                self.assertEqual(lineage.predecessor(relative, data), before)
                self.assertEqual(lineage.predecessor(relative, before), before)
        cli_row = rows['files']['src/adaptive_inference/cli.py']
        self.assertEqual(
            cli_row['predecessor_sha256'],
            'a13d6c2c52445884f2ee9897eb7fadb75188339be4472db98bd760c18bce5ecf',
        )
        self.assertNotEqual(cli_row['successor_sha256'], cli_row['predecessor_sha256'])
        ct_row = rows['files']['tests/continuation_timeout_lineage.py']
        self.assertEqual(
            ct_row['predecessor_sha256'],
            '81de8bdcff663fe84d3f248a4f69e56b33c3fd6410d19e3b1722f92d85165917',
        )
        self.assertNotEqual(ct_row['successor_sha256'], ct_row['predecessor_sha256'])
        for relative, pin in rows['preserved_manifests'].items():
            self.assertEqual(hashlib.sha256((lineage.ROOT / relative).read_bytes()).hexdigest(), pin)

    def test_unknown_byte_and_semantic_edits_are_not_projected(self):
        for relative in lineage.record()['files']:
            data = (lineage.ROOT / relative).read_bytes()
            for extra in (b'\n# unreviewed colab source\n', b'\nunreviewed = True\n'):
                with self.subTest(relative=relative, extra=extra):
                    changed = data + extra
                    self.assertEqual(lineage.predecessor(relative, changed), changed)

    def test_runtime_closure_requires_all_10_colab_additions_and_preserves_77_baseline_pins(self):
        rows = lineage.record()
        current = self.current_runtime()
        original = dict(current)
        self.assertEqual(len(rows['baseline_runtime']), 77)
        self.assertEqual(len(rows['additions']), 11)
        result = lineage.runtime_view(current)
        self.assertEqual(current, original)
        self.assertEqual(
            {name: hashlib.sha256(data).hexdigest() for name, data in result.items()},
            rows['baseline_runtime'],
        )
        self.assertEqual(lineage.runtime_view(result), result)
        for name in current:
            changed = dict(current)
            changed[name] += b'\n# unreviewed\n'
            with self.subTest(name=name), self.assertRaisesRegex(AssertionError, 'runtime source'):
                lineage.runtime_view(changed)
        for name in (*rows['additions'], 'cli.py', 'task_spec.py'):
            changed = dict(current)
            del changed[name]
            with self.subTest(missing=name), self.assertRaisesRegex(AssertionError, 'runtime closure'):
                lineage.runtime_view(changed)
        with self.assertRaisesRegex(AssertionError, 'runtime closure'):
            lineage.runtime_view({**current, 'unreviewed.py': b'pass\n'})

    def test_ast_projection_requires_exact_current_cli_bytes_even_for_comment_only_change(self):
        relative = 'cli.py'
        source = 'src/adaptive_inference/' + relative
        target = lineage.ROOT / source
        data = target.read_bytes()
        tree = ast.parse(data)
        row = lineage.record()['files'][source]
        self.assertEqual(fingerprint(lineage.restore(tree, relative)), row['predecessor_ast_sha256'])
        self.assertEqual(fingerprint(tree), row['successor_ast_sha256'])
        changed = ast.parse(data + b'\nunreviewed = True\n')
        self.assertEqual(fingerprint(lineage.restore(changed, relative)), fingerprint(changed))
        original_read = Path.read_bytes

        def read(path):
            raw = original_read(path)
            return raw + b'\n# same AST\n' if path == target else raw

        with mock.patch.object(Path, 'read_bytes', read):
            with self.assertRaisesRegex(AssertionError, 'colab-linux-runtime source'):
                lineage.restore(tree, relative)

    def test_predecessor_and_successor_identity_tampering_is_refused(self):
        rows = lineage.record()
        relative = 'src/adaptive_inference/cli.py'
        data = (lineage.ROOT / relative).read_bytes()
        for field in ('predecessor_source', 'predecessor_sha256', 'predecessor_ast_sha256', 'successor_ast_sha256'):
            changed = deepcopy(rows)
            changed['files'][relative][field] = '0' * 64
            with self.subTest(field=field), mock.patch.object(lineage, 'record', return_value=changed):
                with self.assertRaisesRegex(AssertionError, 'colab-linux-runtime'):
                    lineage.predecessor(relative, data)

    def test_legacy_disposable_roots_do_not_receive_an_unbound_projection(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data = b'pass\n'
            tree = ast.parse(data)
            self.assertEqual(lineage.inputs(root), [])
            self.assertEqual(lineage.predecessor('src/adaptive_inference/cli.py', data, root), data)
            self.assertEqual(lineage.runtime_view({'unknown.py': data}, root), {'unknown.py': data})
            self.assertIs(lineage.restore(tree, 'cli.py', root), tree)


if __name__ == '__main__':
    unittest.main()
