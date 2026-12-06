# -*- coding: utf-8 -*-
"""imports.76, M4: the guide keeps its details, its header is always fresh, and the audio block's slip is fixed.

  set_attrs  xmltv.set_attrs asked `attr in elem`, which tests the element's CHILDREN, so no attribute was ever
             copied: every load of pseudotv.xml (and every imported guide, parseExternalSource) dropped the rating
             and star-rating systems (ACB, VCHIP, MPAA), the subtitle type (teletext), previously-shown, the
             programme's pdc-start / vps-start / showview / videoplus / clumpidx, the review's attributes and the
             <tv> header; the next save wrote the guide without them. It now reads elem.attrib, empty values too.
  loadData   returns a fresh header and reads nothing. Reading the file's header (now that set_attrs finds it)
             would be a trap: the writers that render a copy's header as loaded (chkImports, the import sync's
             flush, renderCleanedFiles) would write back the file's own date for ever.
  F7         Writer.addProgramme re-bound `p` to the audio block's <present>, so every element after it
             (previously-shown, premiere, new, subtitles, rating, star-rating, review) went inside <present>.

Every test runs the REAL xmltv reader and Writer (renderers.render_xmltv) and, for the header, the REAL XMLTVS
reading through kodi_faithful.FaithfulFile. Each test named "fails on imports.75" fails against 57c970c6's code for
the reason given; the others pin behaviour that holds on both.
"""
import io
import time
import xml.etree.ElementTree as ET

import pytest
import xbmc
import xbmcvfs

import channels as channels_mod
import loopguard_helpers
import renderers
import xmltv as xmltv_mod
import xmltvs as xmltvs_mod
from kodi_faithful import install_files


CUSTOM = 'c' * 32 + '@PseudoTV_Live'
HEADER = {'date': '20991201000000', 'generator-info-name': 'Gen', 'generator-info-url': 'gen.id',
          'source-info-name': 'Src', 'source-info-url': 'src.id'}
START, STOP = '20991201100000 +0000', '20991201110000 +0000'


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    """The guide's ERROR memory starts empty; the reader's and the renderer's log lines are dropped."""
    monkeypatch.setattr(xmltv_mod, '_READ_ERRORS', loopguard_helpers.Failures(), raising=False)
    monkeypatch.setattr(xmltv_mod, 'log', lambda msg, level=xbmc.LOGDEBUG: None)


def _channel():
    return {'id': CUSTOM, 'display-name': [('Uno', 'es')], 'icon': [{'src': 'logo.png'}]}


def _detailed():
    """A programme with every attribute the reader and the Writer share."""
    return {'channel': CUSTOM, 'start': START, 'stop': STOP, 'catchup-id': '',
            'pdc-start': '20991201095900 +0000', 'vps-start': '20991201100000 +0000', 'showview': '12345',
            'videoplus': '678', 'clumpidx': '0/2',
            'title': [('Show', 'es')], 'desc': [('Plot', 'es')],
            'previously-shown': {'start': '20200101000000 +0000', 'channel': 'older.channel'},
            'subtitles': [{'type': 'teletext', 'language': ('es', '')}, {'type': 'onscreen'}],
            'rating': [{'system': 'ACB', 'value': '12'}, {'system': 'VCHIP', 'value': 'TV-14'}],
            'star-rating': [{'system': 'IMDb', 'value': '7/10'}],
            'review': [{'type': 'text', 'source': 'Daily', 'reviewer': 'Ana', 'value': 'Good'}]}


def _empty_values():
    """A programme whose attributes are there but empty: the file holds them, so they are kept."""
    return {'channel': CUSTOM, 'start': '20991201110000 +0000', 'stop': '20991201120000 +0000', 'catchup-id': '',
            'pdc-start': '', 'clumpidx': '', 'title': [('Other', 'es')],
            'subtitles': [{'type': ''}], 'rating': [{'system': '', 'value': '0'}],
            'star-rating': [{'system': '', 'value': '1/10'}],
            'review': [{'type': '', 'source': '', 'reviewer': '', 'value': 'Fine'}]}


def _render(programmes, channels=None, header=None):
    out = renderers.render_xmltv({'data': dict(header or HEADER), 'channels': channels or [_channel()],
                                  'recordings': [], 'programmes': programmes})
    assert out is not None
    return out


# ================================================================ set_attrs: render, read, render

def test_render_read_render_keeps_every_attribute_byte_for_byte():
    """THE DETAILS (M4). What the Writer writes, the reader reads back, so a load and a save change nothing.
    Fails on imports.75: the second render had no rating or star-rating system, no subtitle type, an empty
    previously-shown, no programme attributes and no review attributes."""
    first = _render([_detailed(), _empty_values()])
    channels, programmes = xmltv_mod.read_channels(io.BytesIO(first)), xmltv_mod.read_programmes(io.BytesIO(first))
    assert _render(programmes, channels=channels) == first
    assert xmltv_mod.read_guide(io.BytesIO(first))[1:] == (channels, programmes)
    assert programmes[0]['rating'] == [{'system': 'ACB', 'value': '12'}, {'system': 'VCHIP', 'value': 'TV-14'}]
    assert programmes[0]['subtitles'][0] == {'type': 'teletext', 'language': ('es', '')}
    assert programmes[0]['previously-shown'] == {'start': '20200101000000 +0000', 'channel': 'older.channel'}
    assert [programmes[0][a] for a in ('pdc-start', 'vps-start', 'showview', 'videoplus', 'clumpidx')] == \
        ['20991201095900 +0000', '20991201100000 +0000', '12345', '678', '0/2']
    assert programmes[0]['review'] == [{'type': 'text', 'source': 'Daily', 'reviewer': 'Ana', 'value': 'Good'}]


def test_an_empty_attribute_value_is_kept():
    """An attribute that is there with an empty value is in the file: it is copied as it is (and written back).
    Fails on imports.75: nothing was copied."""
    first = _render([_empty_values()])
    programme = xmltv_mod.read_programmes(io.BytesIO(first))[0]
    assert programme['pdc-start'] == '' and programme['clumpidx'] == ''
    assert programme['rating'] == [{'system': '', 'value': '0'}] and programme['subtitles'] == [{'type': ''}]
    assert programme['review'] == [{'type': '', 'source': '', 'reviewer': '', 'value': 'Fine'}]
    assert b'pdc-start=""' in first and b'<rating system="">' in first


def test_set_attrs_reads_the_attributes_not_the_children():
    """Fails on imports.75: `attr in elem` looked for a child element equal to the name."""
    elem = ET.fromstring('<rating system="ACB" lang=""><system>child</system><value>12</value></rating>')  # noqa: S314 -- the test's own XML
    found = {}
    xmltv_mod.set_attrs(found, elem, ('system', 'lang', 'missing'))
    assert found == {'system': 'ACB', 'lang': ''}


def test_read_data_returns_the_header():
    """Fails on imports.75: {} for any header."""
    text = ('<tv date="20200101000000" source-info-url="src.id" source-info-name="Src" source-data-url="data.id" '
            'generator-info-name="Gen" generator-info-url="gen.id" other="x"><channel id="%s"><display-name>Uno'
            '</display-name><icon src="logo.png" /></channel></tv>' % (CUSTOM,))
    assert xmltv_mod.read_data(io.BytesIO(text.encode('utf-8'))) == {
        'date': '20200101000000', 'source-info-url': 'src.id', 'source-info-name': 'Src',
        'source-data-url': 'data.id', 'generator-info-name': 'Gen', 'generator-info-url': 'gen.id'}
    assert xmltv_mod.HEADER_ATTRS == ('date', 'source-info-url', 'source-info-name', 'source-data-url',
                                      'generator-info-name', 'generator-info-url')


def test_an_imported_guide_keeps_its_rating_system():
    """An import's guide (parseExternalSource, the same programme reader) keeps the systems the box's imports send
    (epg.best and the autonomiques send ACB ratings, star ratings with a system and teletext subtitles). Fails on
    imports.75: rating, star-rating and subtitles came without them."""
    source = ('<?xml version="1.0" encoding="UTF-8"?><tv><channel id="La1"><display-name>La 1</display-name></channel>'
              '<programme start="%s" stop="%s" channel="La1"><title>Telediario</title>'
              '<subtitles type="teletext" /><rating system="ACB"><value>12</value></rating>'
              '<star-rating system="TMDb"><value>6/10</value></star-rating></programme></tv>' % (START, STOP))
    items = list(xmltv_mod.parseExternalSource(source.encode('utf-8')))
    programmes = [d for kind, d in items if kind == 'programme']
    assert len(programmes) == 1
    assert programmes[0]['rating'] == [{'system': 'ACB', 'value': '12'}]
    assert programmes[0]['star-rating'] == [{'system': 'TMDb', 'value': '6/10'}]
    assert programmes[0]['subtitles'] == [{'type': 'teletext'}]


# ================================================================ loadData: the header is never the file's

class _NoPlaylist(object):
    """A guide copy's playlist that is never asked for anything here (every channel has its programmes)."""

    def delStation(self, item):
        raise AssertionError('no station is removed here')

    def delRecording(self, item):
        raise AssertionError('no recording is removed here')


def test_an_old_header_date_is_written_as_today(monkeypatch, tmp_path):
    """Behaviour pin (the trap): a guide whose header says 2020 is loaded and rendered as loaded (chkImports' way,
    render_xmltv(xmltv.XMLTVDATA)); the written header is today's and the add-on's, never the file's."""

    class _Channels(object):
        def __init__(self, *a, **k): pass

        def getChannels(self):
            return [{'id': CUSTOM, 'enabled': True}]

        def getImports(self):
            return []
    monkeypatch.setattr(channels_mod, 'Channels', _Channels)
    monkeypatch.setattr(xmltvs_mod.XMLTVS, 'log', lambda self, msg, level=xbmc.LOGDEBUG: None)
    old = dict(HEADER, date='20200101000000', **{'generator-info-name': 'Old generator'})
    path = tmp_path / 'pseudotv.xml'
    path.write_bytes(_render([_detailed()], header=old))
    install_files(monkeypatch, xbmcvfs)
    days = {time.strftime('%Y%m%d')}
    guide = xmltvs_mod.XMLTVS(file=str(path), writable=False, m3u=_NoPlaylist())
    out = renderers.render_xmltv(guide.XMLTVDATA)
    days.add(time.strftime('%Y%m%d'))
    header = ET.fromstring(out).attrib  # noqa: S314 -- the test's own XML
    assert guide.loadFailed is False and header['date'][:8] in days
    assert header['generator-info-name'] != 'Old generator' and not header['date'].startswith('2020')


# ================================================================ F7: the audio block's <present>

def test_elements_after_an_audio_present_stay_in_the_programme():
    """Fails on imports.75: previously-shown, premiere, new, subtitles, rating, star-rating and review were written
    inside <audio><present>."""
    programme = dict(_detailed(), audio={'stereo': 'stereo', 'present': True}, premiere=('Estreno', 'es'), new=True)
    prog = ET.fromstring(_render([programme])).find('programme')  # noqa: S314 -- the test's own XML
    children = [child.tag for child in prog]
    for tag in ('previously-shown', 'premiere', 'new', 'subtitles', 'rating', 'star-rating', 'review'):
        assert tag in children, tag
    present = prog.find('audio/present')
    assert present is not None and present.text == 'yes' and list(present) == []
    assert [child.tag for child in prog.find('audio')] == ['stereo', 'present']
    absent = dict(programme, audio={'present': False})
    assert ET.fromstring(_render([absent])).find('programme/audio/present').text == 'no'  # noqa: S314 -- the test's own XML


def test_a_guide_without_an_audio_present_renders_as_before():
    """Behaviour pin: the box's guide has no audio <present>; such data renders byte-identical (the bytes as
    imports.75 writes them)."""
    programme = {'channel': CUSTOM, 'start': START, 'stop': STOP, 'catchup-id': '', 'title': [('Show', 'es')],
                 'audio': {'stereo': 'stereo'}, 'rating': [{'system': 'VCHIP', 'value': 'TV-14'}], 'new': True}
    assert _render([programme]) == (
        b'<?xml version=\'1.0\' encoding=\'utf-8\'?>\n<tv date="20991201000000" source-info-url="src.id" '
        b'source-info-name="Src" generator-info-url="gen.id" generator-info-name="Gen">\n'
        b'  <channel id="cccccccccccccccccccccccccccccccc@PseudoTV_Live">\n    <display-name lang="es">Uno</display-name>\n'
        b'    <icon src="logo.png" />\n  </channel>\n'
        b'  <programme start="20991201100000 +0000" channel="cccccccccccccccccccccccccccccccc@PseudoTV_Live" '
        b'catchup-id="" stop="20991201110000 +0000">\n    <title lang="es">Show</title>\n    <audio>\n'
        b'      <stereo>stereo</stereo>\n    </audio>\n    <new />\n    <rating system="VCHIP">\n'
        b'      <value>TV-14</value>\n    </rating>\n  </programme>\n</tv>\n')
