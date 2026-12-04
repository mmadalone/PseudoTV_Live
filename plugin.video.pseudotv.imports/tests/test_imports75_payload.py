# -*- coding: utf-8 -*-
"""imports.75, fix 3 (F1 of the 2026-12-02 review): the hidden data in a guide description is unpacked as
plain data only.

A Custom programme's description ends with the add-on's marker [COLOR item="..."][/COLOR], a compressed
Python pickle of the channel and show details (Globals._encodePlot). Globals._decodePlot read it from ANY
programme the TV shows, imported ones included (the restart and replay-end checks, the context menu), and
a pickle can name any function for the unpickler to call: a crafted description in an internet guide feed
could have run code inside Kodi. Now:
  - _decodePlot unpacks through FileAccess.loadPlainPICKLE, the "Restricting Globals" pattern of Python's
    pickle documentation with nothing allowed: data that names an object to build is refused ({} here),
    with one ERROR line per session; the add-on's own payloads (plain dicts, protocol 4) decode as before;
  - every other pickle reader (cache.db, the memory cache, window properties) is unchanged;
  - the sync strips the marker from imported descriptions (Globals._stripPlotPayload), in linear time.
Each named "fails on imports.74" fails against fc16f9e9's code for the reason given. Those named "fails before the fix stage" fail against this release's code as
first built, before the fixes of the 2026-12-05 review of it (the strip took time growing with the square of a line's length).
"""
import base64
import datetime
import pickle
import urllib.parse
import zlib

import pytest
import xbmc

import globals as globals_mod  # noqa: F401 -- loads the add-on's modules in their own order (fileaccess <-> variables)
import fileaccess
import imports70_sync_rig as sync_rig
import variables
from fileaccess import FileAccess
from variables import Globals


CALLS = []


def record_call(*args):
    """What a crafted payload asks the unpickler to call. It must never run."""
    CALLS.append(args)
    return {'pwned': True}


class _Trap(object):
    def __reduce__(self):
        return (record_call, ('ran',))


class _BuiltinTrap(object):
    """A payload whose function is one of Python's builtins: eval, which runs whatever text it is given (here a
    call of record_call). Protocol 3 and later name it 'builtins.eval', protocol 2 '__builtin__.eval'."""

    def __reduce__(self):
        return (eval, ("__import__('test_imports75_payload').record_call('builtins.eval')",))


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    """No call recorded and the once-per-session refusal line not yet written, in every test."""
    del CALLS[:]
    monkeypatch.setattr(FileAccess, '_plainRefusalLogged', False, raising=False)   # raising=False: the proof run (imports.74)
    lines = []
    monkeypatch.setattr(fileaccess, 'log', lambda msg, level=xbmc.LOGDEBUG: lines.append((msg, level)))
    return lines


def _errors(lines):
    return [m for m, level in lines if level == xbmc.LOGERROR]


def _plot(payload_bytes, text='Plot'):
    """A description with the marker around `payload_bytes` (a pickle), encoded as _encodePlot does."""
    encoded = urllib.parse.quote(base64.b64encode(zlib.compress(payload_bytes, level=1)).decode('ascii'))
    return '%s [COLOR item="%s"][/COLOR]' % (text, encoded)


PAYLOAD = {'citem': {'id': 'a' * 32 + '@PseudoTV_Live', 'number': 7, 'name': 'Señor Cine', 'logo': '',
                     'group': ['Películas'], 'rules': {}, 'radio': False, 'catchup': None},
           'fitem': {'title': 'Show', 'duration': 1575.5, 'episode': 3, 'genre': ['Drama'],
                     'art': {'thumb': ''}, 'runtime': 0, 'resume': [0, 0]},
           'start': 1801000000, 'stop': 1801001575}


@pytest.mark.parametrize('protocol', [2, 3, 4, 5])
def test_the_add_ons_own_payloads_decode_unchanged(fresh, protocol):
    """All 5,615 payloads in the guide of 2026-12-02 were protocol 4 with no object named; protocols 2-5
    of the same plain data decode alike."""
    assert Globals._decodePlot(_plot(pickle.dumps(PAYLOAD, protocol=protocol))) == PAYLOAD
    assert _errors(fresh) == []


def test_a_payload_written_by_encodeplot_round_trips(fresh):
    assert Globals._decodePlot(Globals._encodePlot('Plot', PAYLOAD)) == PAYLOAD


@pytest.mark.parametrize('protocol', [2, 4, 5])
def test_a_payload_that_names_a_function_is_refused_and_the_function_never_runs(fresh, protocol):
    """THE HOLE. Fails on imports.74: record_call ran while the description was decoded."""
    plot = _plot(pickle.dumps({'citem': _Trap()}, protocol=protocol))
    assert Globals._decodePlot(plot) == {}
    assert CALLS == []
    errors = _errors(fresh)
    assert len(errors) == 1 and 'record_call' in errors[0] and 'not unpacked (written once per session)' in errors[0]


@pytest.mark.parametrize('protocol', [2, 3, 4, 5])
def test_a_payload_that_names_a_builtin_is_refused_and_nothing_runs(fresh, protocol):
    """Python's builtins are no exception: eval or exec named in a crafted description would run any code the
    description carries. Fails on imports.74 (record_call ran through eval), and with a restricted unpickler that
    let the builtins module through."""
    assert Globals._decodePlot(_plot(pickle.dumps(_BuiltinTrap(), protocol=protocol))) == {}
    assert CALLS == []
    errors = _errors(fresh)
    assert len(errors) == 1 and 'eval' in errors[0] and 'not unpacked (written once per session)' in errors[0]


def test_the_refusal_is_written_once_per_session(fresh):
    """Fails on imports.74 (no refusal at all)."""
    for value in (_Trap(), datetime.date(2026, 12, 4), {1, 2}):
        assert Globals._decodePlot(_plot(pickle.dumps(value, protocol=2))) == {}
    assert CALLS == [] and len(_errors(fresh)) == 1
    assert len([m for m, level in fresh if level == xbmc.LOGDEBUG and 'not unpacked' in m]) == 2


def test_the_restricted_unpickler_allows_nothing(fresh):
    """The Python documentation's pattern with an empty allow list: even builtins are refused."""
    with pytest.raises(fileaccess._RefusedGlobal) as refused:                 # protocol 2 names Python 2's module
        fileaccess._PlainUnpickler(fileaccess.io.BytesIO(pickle.dumps({1}, protocol=2))).load()
    assert str(refused.value) == repr('__builtin__.set')
    with pytest.raises(fileaccess._RefusedGlobal) as refused:
        fileaccess._PlainUnpickler(fileaccess.io.BytesIO(pickle.dumps(datetime.date(2026, 12, 4), protocol=4))).load()
    assert str(refused.value) == repr('datetime.date')
    assert issubclass(fileaccess._RefusedGlobal, pickle.UnpicklingError)
    assert FileAccess.loadPlainPICKLE(pickle.dumps(['plain', 1, 2.5, None, True, {'k': (1, 2)}], protocol=4)) == \
        ['plain', 1, 2.5, None, True, {'k': (1, 2)}]


def test_damaged_data_answers_none(fresh):
    """A damaged pickle is silent (as loadPICKLE); anything else unexpected is an ERROR."""
    assert FileAccess.loadPlainPICKLE(b'\x80\x04\x95garbage') is None
    assert FileAccess.loadPlainPICKLE(b'') is None and _errors(fresh) == []
    assert FileAccess.loadPlainPICKLE(b'\x80\x09') is None                    # an unknown protocol: ValueError
    assert len(_errors(fresh)) == 1 and 'loadPlainPICKLE failed!' in _errors(fresh)[0]


def test_the_other_pickle_readers_are_unchanged(fresh):
    """cache.db, the memory cache and the window properties still unpack objects (a date, say): only the
    guide-description path is restricted."""
    day = datetime.date(2026, 12, 4)
    assert FileAccess.loadPICKLE(pickle.dumps(day)) == day
    encoded = FileAccess._encodeString({'when': day})
    assert FileAccess._decodeString(encoded) == {'when': day}
    assert FileAccess._decodeString(encoded, plain=True) is None
    assert _errors(fresh) and CALLS == []


def test_a_text_payload_still_decodes():
    """The master-era JSON payload (a str) is not a pickle: unchanged."""
    text = '{"citem": {"id": "x"}}'
    encoded = urllib.parse.quote(base64.b64encode(zlib.compress(text.encode('utf-8'))).decode('ascii'))
    assert Globals._decodePlot('Plot [COLOR item="%s"][/COLOR]' % encoded) == {'citem': {'id': 'x'}}


# ================================================================ the marker strip

@pytest.mark.parametrize('text, stripped', [
    ('A plain description', 'A plain description'),
    ('Plot [COLOR item="abc"][/COLOR]', 'Plot '),
    ('a[COLOR item="x"][/COLOR]b[COLOR item="y"][/COLOR]c', 'abc'),
    ('[COLOR item=[COLOR item="a"][/COLOR]"b"][/COLOR]', ''),                    # one removal makes another
    ('[COLOR item="[COLOR item="a"][/COLOR]"][/COLOR]', '"][/COLOR]'),
    ('[COLOR red]Rojo[/COLOR] [COLOR item=', '[COLOR red]Rojo[/COLOR] [COLOR item='),
])
def test_the_marker_is_stripped_until_none_is_left(text, stripped):
    out = Globals._stripPlotPayload(text)
    assert out == stripped and variables.PLOT_PAYLOAD_RE.search(out) is None


@pytest.mark.parametrize('value', [None, ['x'], 5, ''])
def test_anything_else_is_returned_as_it_is(value):
    assert Globals._stripPlotPayload(value) is value


def test_the_decoder_reads_the_same_marker():
    assert variables.PLOT_PAYLOAD_RE.pattern == r'\[COLOR item=\"(.+?)\"]\[/COLOR]'


FRAGMENTS = ('[COLOR item="', '"][/COLOR]', 'a', 'b', '\n', '"', ']', '[', '[COLOR it', 'em="', '"][/CO', 'LOR]',
             '[COLOR item=', '[/COLOR]', ' ', 'é')


def test_one_strip_pass_is_the_regexs_pass():
    """Globals._dropPlotPayloads is PLOT_PAYLOAD_RE.sub('', text) in linear time (the 2026-12-05 review): the same
    answer for 5,000 texts made of the marker's pieces, newlines and look-alikes (a fixed seed)."""
    import random
    rnd = random.Random(75)  # noqa: S311 -- a fixed-seed sample of test texts, not a secret
    for _ in range(5000):
        text = ''.join(rnd.choice(FRAGMENTS) for _ in range(rnd.randint(0, 14)))
        assert Globals._dropPlotPayloads(text) == variables.PLOT_PAYLOAD_RE.sub('', text), repr(text)


def _nested(depth):
    """A crafted marker that forms a new one each time the innermost is taken out, `depth` levels deep: each level
    wraps the one inside it as '[COLOR' + inner + ' item="x"][/COLOR]' (built in one go, not level by level)."""
    return 'Plot ' + '[COLOR' * (depth - 1) + '[COLOR item="x"][/COLOR]' + ' item="x"][/COLOR]' * (depth - 1)


def test_crafted_descriptions_are_stripped_in_linear_time():
    """The import sync strips every imported description. Fails before the fix stage: 64 KB of marker openings without
    an end on one line took about 3 s there (the regex tried each opening up to the line's end), and a marker nested
    many levels deep took one regex pass per level. Now each pass is linear and at most eight are made; what is left of
    a deeper crafted marker is defused (its quote becomes an apostrophe), so no marker survives. 640 KB of openings
    and a marker nested 20,000 levels deep each take well under a second (a pass that skipped one opening at a time,
    or passes without a limit, took 23 s and 12 s for them)."""
    import time
    for size in (64 * 1024, 640 * 1024):
        openings = '[COLOR item="x' * (size // 14)
        started = time.monotonic()
        assert Globals._stripPlotPayload(openings) == openings                 # nothing to cut: no marker ends
        assert time.monotonic() - started < 1.0, size
    for depth in (2000, 20000):
        started = time.monotonic()
        out = Globals._stripPlotPayload(_nested(depth))
        assert time.monotonic() - started < 1.0, depth
        assert out.startswith('Plot ') and '[COLOR item="' not in out and variables.PLOT_PAYLOAD_RE.search(out) is None


@pytest.mark.parametrize('depth', [1, 3, 8])
def test_a_nested_marker_up_to_eight_deep_is_removed_whole(depth):
    """As the regex loop did before the fix stage: each pass takes the innermost marker out and the text around it closes into
    the next, until none is left; eight levels still go whole."""
    assert Globals._stripPlotPayload(_nested(depth)) == 'Plot '


def test_imported_descriptions_lose_the_marker(tmp_path, monkeypatch):
    """Fails on imports.74: an imported programme kept the marker, which the TV's checks then decoded."""
    rig = sync_rig.make_rig(tmp_path, monkeypatch)
    crafted = _plot(pickle.dumps({'citem': _Trap()}), text='Noticias')
    now = rig.now
    guide = sync_rig.guide_xml([sync_rig.show(now - 3600, now + 3600, 'Telediario', desc=crafted),
                                sync_rig.show(now + 3600, now + 7200, 'Tiempo', desc='Previsión')])
    run = sync_rig.sync(rig, monkeypatch, sync_rig.entry(rig), guide=guide, chans=sync_rig.records(link=False))
    descs = [p['desc'][0][0] for p in sync_rig.on(run, sync_rig.C1)]
    assert descs == ['Noticias ', 'Previsión']
    assert CALLS == []


def test_every_imported_description_loses_the_marker(tmp_path, monkeypatch):
    """A feed programme with a description in two languages: both lose the marker, not only the first (the
    2026-12-05 review of the tests: stripping item['desc'][0] alone passed the suite)."""
    from xml.sax.saxutils import escape
    rig = sync_rig.make_rig(tmp_path, monkeypatch)
    now = rig.now
    first = _plot(pickle.dumps({'citem': _Trap()}), text='Noticias')
    second = _plot(pickle.dumps({'citem': _Trap()}), text='News')
    guide = sync_rig.guide_xml([sync_rig.show(now - 3600, now + 3600, 'Telediario', desc=first)])
    guide = guide.replace(b'</desc>', ('</desc><desc lang="en">%s</desc>' % escape(second)).encode('utf-8'), 1)
    run = sync_rig.sync(rig, monkeypatch, sync_rig.entry(rig), guide=guide, chans=sync_rig.records(link=False))
    assert [text for p in sync_rig.on(run, sync_rig.C1) for text, _lang in p['desc']] == ['Noticias ', 'News ']
    assert CALLS == []
