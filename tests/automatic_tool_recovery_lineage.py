"""Exact automatic-tool-recovery source view before historical pending-tool evidence.

Reuse pending_tool_lineage's complete-file SHA and portable-AST projection. Retained
9242434 sources are data, never imported or executed. Current automatic recovery behavior
has separate tests; this view does not transfer historical qualification.
"""
import ast
import hashlib
import json
from pathlib import Path

from paused_expiry_lineage import fingerprint
import colab_linux_lineage

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = 'provenance/automatic-tool-recovery'
CI_FIXTURES = 'provenance/ci-fixtures/2026-11-09'
CI_FIXTURE_FILES = {'tests/test_continuation_host.py', 'tests/test_desktop_mailbox_runtime.py'}


def ci_fixture_record(root):
    path = root / CI_FIXTURES / 'record.json'
    if not path.exists():
        return None
    rows = json.loads(path.read_bytes())
    if set(rows['files']) != CI_FIXTURE_FILES:
        raise AssertionError('Changed CI fixture source set')
    return rows


def ci_fixture_inputs(root):
    rows = ci_fixture_record(root)
    if rows is None:
        return []
    return [root / CI_FIXTURES / 'record.json',
            *(root / CI_FIXTURES / 'predecessor' / relative for relative in sorted(CI_FIXTURE_FILES))]


def ci_fixture_predecessor(relative, data, root):
    """Reuse exact-file projection for later test-only timing corrections.

    Archived fixtures are data only. Their old qualification does not apply to
    the corrected tests, and unknown bytes still face unchanged inner checks.
    """
    if relative not in CI_FIXTURE_FILES:
        return data
    rows = ci_fixture_record(root)
    if rows is None:
        return data
    row = rows['files'][relative]
    expected = CI_FIXTURES + '/predecessor/' + relative
    if row['predecessor_source'] != expected:
        raise AssertionError('Changed CI fixture predecessor path')
    before = (root / expected).read_bytes()
    if hashlib.sha256(before).hexdigest() != row['predecessor_sha256']:
        raise AssertionError('Changed CI fixture predecessor bytes')
    return before if hashlib.sha256(data).hexdigest() == row['successor_sha256'] else data


def record(root=None):
    root = ROOT if root is None else root
    path = root / ARCHIVE / 'source-lineage.json'
    return json.loads(path.read_bytes()) if path.exists() else None


def inputs(root=None):
    root = ROOT if root is None else root
    rows = record(root)
    if rows is None:
        return [*ci_fixture_inputs(root), *colab_linux_lineage.inputs(root)]
    return [root / ARCHIVE / 'source-lineage.json',
            *(root / row['predecessor_source'] for row in rows['files'].values()),
            *ci_fixture_inputs(root),
            *colab_linux_lineage.inputs(root)]


def retained(relative, row, root):
    expected = ARCHIVE + '/predecessor/' + relative
    if (not relative.startswith(('src/adaptive_inference/', 'tests/'))
            or '\\' in relative or any(part in ('', '.', '..') for part in relative.split('/'))
            or row['predecessor_source'] != expected):
        raise AssertionError('Changed automatic-tool-recovery predecessor path: ' + relative)
    before = (root / expected).read_bytes()
    if (hashlib.sha256(before).hexdigest() != row['predecessor_sha256']
            or fingerprint(ast.parse(before)) != row['predecessor_ast_sha256']):
        raise AssertionError('Changed automatic-tool-recovery predecessor identity: ' + relative)
    return before


def predecessor(relative, data, root=None):
    """Project known complete successor bytes; unknown bytes remain unknown."""
    root = ROOT if root is None else root
    data = colab_linux_lineage.predecessor(relative, data, root)
    data = ci_fixture_predecessor(relative, data, root)
    rows = record(root)
    row = None if rows is None else rows['files'].get(relative)
    if row is None:
        return data
    before = retained(relative, row, root)
    if hashlib.sha256(data).hexdigest() == row['successor_sha256']:
        if fingerprint(ast.parse(data)) != row['successor_ast_sha256']:
            raise AssertionError('Changed automatic-tool-recovery successor AST: ' + relative)
        return before
    return data


def runtime_view(current, root=None):
    """Require the complete 77-module closure before restoring pending-tool sources."""
    root = ROOT if root is None else root
    rows = record(root)
    result = dict(current)
    if rows is None:
        return colab_linux_lineage.runtime_view(result, root)
    baseline = rows['baseline_runtime']
    # Already projected exact predecessors are allowed for composed readers.
    if set(result) == set(baseline):
        if {name: hashlib.sha256(data).hexdigest() for name, data in result.items()} == baseline:
            return result
    result = colab_linux_lineage.runtime_view(result, root)
    if set(result) != set(baseline):
        raise AssertionError('Changed automatic-tool-recovery runtime closure')
    for name, pin in baseline.items():
        result[name] = predecessor('src/adaptive_inference/' + name, result[name], root)
        if hashlib.sha256(result[name]).hexdigest() != pin:
            raise AssertionError('Changed automatic-tool-recovery runtime source: ' + name)
    return result


def restore(tree, relative, root=None):
    """AST restoration also requires exact complete on-disk successor bytes."""
    root = ROOT if root is None else root
    tree = colab_linux_lineage.restore(tree, relative, root)
    rows = record(root)
    source = 'src/adaptive_inference/' + relative
    row = None if rows is None else rows['files'].get(source)
    if row is None or fingerprint(tree) != row['successor_ast_sha256']:
        return tree
    data = colab_linux_lineage.predecessor(source, (root / source).read_bytes(), root)
    if hashlib.sha256(data).hexdigest() != row['successor_sha256']:
        raise AssertionError('Changed complete reboot-budget source (automatic-tool-recovery source): ' + relative)
    return ast.parse(predecessor(source, data, root))
