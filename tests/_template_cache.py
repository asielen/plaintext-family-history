"""
_template_cache.py - compile each page template once per test process.

Every site build makes a fresh Jinja environment and compiles its page
templates from source: about 1.3 s of the 1.6 s a small test build takes.
The tests build the site hundreds of times in one process, so the compiled
templates are kept in memory (Jinja's own bytecode cache) and every later
build loads them instead of compiling again. Jinja checks the template's
source on every load: a changed template is compiled afresh.

What a template compiles to also depends on how its environment is set up
(how it escapes, its filters, its syntax), so each setup keeps its own
compiled copy: a build only ever reuses what an identical environment made.
Only the tests use this (tests/conftest.py installs it); the tools compile as
they always have.
"""

from __future__ import annotations

import jinja2
from jinja2 import bccache

_LEXER = ('block_start_string', 'block_end_string', 'variable_start_string',
          'variable_end_string', 'comment_start_string', 'comment_end_string',
          'line_statement_prefix', 'line_comment_prefix', 'trim_blocks', 'lstrip_blocks',
          'newline_sequence', 'keep_trailing_newline', 'optimized', 'is_async')


def _named(fn) -> str:
    """A filter by its name; one made inside a function (which may carry its
    own values) by its identity too, so it is never taken for another."""
    qual = getattr(fn, '__qualname__', None)
    if qual is None or '<locals>' in qual:
        return f'{qual}@{id(fn)}'
    return f'{getattr(fn, "__module__", "")}.{qual}'


def _setup(environment, name: str) -> tuple:
    """Everything about `environment` that what `name` compiles to depends on."""
    escape = environment.autoescape
    return (tuple(getattr(environment, k) for k in _LEXER),
            escape(name) if callable(escape) else escape,
            None if environment.finalize is None else _named(environment.finalize),
            type(environment.code_generator_class).__qualname__,
            tuple(sorted(environment.extensions)),
            tuple(sorted((k, _named(f)) for k, f in environment.filters.items())),
            tuple(sorted((k, _named(f)) for k, f in environment.tests.items())))


class SharedTemplateCache(jinja2.BytecodeCache):
    def __init__(self) -> None:
        self._compiled: dict[str, bytes] = {}

    def get_bucket(self, environment, name, filename, source):
        key = self.get_cache_key(name, filename) + repr(_setup(environment, name))
        bucket = bccache.Bucket(environment, key, self.get_source_checksum(source))
        self.load_bytecode(bucket)
        return bucket

    def load_bytecode(self, bucket) -> None:
        code = self._compiled.get(bucket.key)
        if code is not None:
            bucket.bytecode_from_string(code)   # resets itself if the source changed

    def dump_bytecode(self, bucket) -> None:
        self._compiled[bucket.key] = bucket.bytecode_to_string()


SHARED = SharedTemplateCache()
_installed = False


def install() -> None:
    """Every Jinja environment made from here on, that names no cache of its
    own, shares the compiled templates."""
    global _installed
    if _installed:
        return
    _installed = True
    real_init = jinja2.Environment.__init__

    def init(self, *args, **kwargs):
        real_init(self, *args, **kwargs)
        if self.bytecode_cache is None:
            self.bytecode_cache = SHARED

    jinja2.Environment.__init__ = init
