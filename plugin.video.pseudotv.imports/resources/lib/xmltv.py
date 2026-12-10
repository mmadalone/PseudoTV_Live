#   Copyright (C) 2025 Lunatixz
#
#
# This file is part of PseudoTV.
#
# PseudoTV is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# PseudoTV is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with PseudoTV.  If not, see <http://www.gnu.org/licenses/>.

""" 
MODIFIED FROM
xmltv.py - Python interface to XMLTV format, based on XMLTV.py

Copyright (C) 2001 James Oakley <jfunk@funktronics.ca>

This library is free software: you can redistribute it and/or modify it under
the terms of the GNU Lesser General Public License as published by the Free
Software Foundation; either version 3 of the License, or (at your option) any
later version.

This program is distributed in the hope that it will be useful, but WITHOUT ANY
WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
PARTICULAR PURPOSE. See the GNU Lesser General Public License for more details.

You should have received a copy of the GNU Lesser General Public License along
with this software; if not, see <http://www.gnu.org/licenses/>.
"""
# https://github.com/kodi-pvr/pvr.iptvsimple#supported-m3u-and-xmltv-elements

import codecs              # madteevee (imports fork, imports.76): the strict incremental UTF-8 decoder of _readGuide
import threading
import loopguard_helpers   # madteevee (imports fork, imports.75): describe + the once-per-cause memory

from globals               import *
from xml.etree.ElementTree import XMLPullParser   # imports.76: _readGuide's streaming parser

# The Python-XMLTV version
VERSION = "1.4.4_PSEUDOTV"

# madteevee (imports fork, imports.75): the characters XML 1.0 forbids in a
# document (its Char production: everything below 0x20 except tab, newline and
# carriage return; the surrogates; U+FFFE and U+FFFF). ElementTree writes them
# as they are, and then every XML reader, this add-on's own included, rejects
# the WHOLE guide ("not well-formed"); a lone surrogate (it can come from a
# JSON-RPC text) is written as a character reference (&#55357;, ElementTree's
# xmlcharrefreplace), which every XML reader rejects as well ("reference to
# invalid character number"), so the guide is saved and then reads as broken.
# One stray vertical tab in a library plot was enough (2026-12-02 review, E3). The Writer drops them from every text and
# attribute it writes; output for clean data is byte-identical. A str pattern
# (render_xmltv holds no bytes constant).
_XML_ILLEGAL = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]')


def _xml_text(value):
    """A text value with the characters XML forbids removed; anything that is
    not a str is returned as it is (the Writer converts or rejects it)."""
    if isinstance(value, str): return _XML_ILLEGAL.sub('', value)
    return value


# madteevee (imports fork, imports.75): the distinct guide read errors this
# session has written at ERROR (read_error): each cause once, repeats at DEBUG.
# The guide is loaded several times a pass (imports.76: each load reads the
# file once, read_guide; it read it three times), so an unreadable file would
# otherwise repeat the same line many times a minute.
# The lock: loads run on several threads.
_READ_ERRORS      = loopguard_helpers.Failures()
_READ_ERRORS_LOCK = threading.Lock()

# madteevee (imports fork, imports.76): the guide is read in pieces of this many
# bytes (_guide_chunks). Kodi's File.readBytes(n) reads at most n bytes (0, or
# more than the file holds, means the rest of the file: never asked for here).
GUIDE_READ_CHUNK = 64 * 1024

# madteevee (imports fork, imports.76): the <tv> attributes read_data / read_guide
# return (the tuple was inline in read_data).
HEADER_ATTRS = ('date', 'source-info-url', 'source-info-name', 'source-data-url', 'generator-info-name', 'generator-info-url')

# The date format used in XMLTV (the %Z will go away in 0.6)
locale           = DEFAULT_ENCODING  #'utf-8'
date_format      = DTZFORMAT         #'%Y%m%d%H%M%S %Z'
date_format_notz = DTFORMAT          #'%Y%m%d%H%M%S'

def set_attrs(d, elem, attrs):
    """
    set_attrs(d, elem, attrs) -> None

    Add any attributes in 'attrs' found in 'elem' to 'd'

    madteevee (imports fork, imports.76): looked up in elem.attrib. `attr in
    elem` asked whether the element has a CHILD element equal to the name,
    which never holds, so no attribute was ever copied: the guide header, the
    rating and star-rating systems (an ACB rating), the subtitle type
    (teletext), previously-shown and the programme's pdc-start / vps-start /
    showview / videoplus / clumpidx were dropped at every load, and the next
    save wrote the guide without them. An empty value is copied too: it is in
    the file, and the Writer writes it back as it was.
    """
    for attr in attrs:
        if attr in elem.attrib:
            d[attr] = elem.attrib[attr]

def set_boolean(d, name, elem):
    """
    set_boolean(d, name, elem) -> None

    If element, 'name' is found in 'elem', set 'd'['name'] to a boolean
    from the 'yes' or 'no' content of the node
    """
    node = elem.find(name)
    if node is not None:
        if node.text.lower() == 'yes':
            d[name] = True
        elif node.text.lower() == 'no':
            d[name] = False

def append_text(d, name, elem, with_lang=True):
    """
    append_text(d, name, elem, with_lang=True) -> None

    Append any text nodes with 'name' found in 'elem' to 'd'['name']. If
    'with_lang' is 'True', a tuple of ('text', 'lang') is appended
    """
    for node in elem.findall(name):
        if node is not None:
            if name not in d:
                d[name] = []
            if with_lang:
                d[name].append((node.text, node.get('lang', '')))
            else:
                d[name].append(node.text)

def set_text(d, name, elem, with_lang=True):
    """
    set_text(d, name, elem, with_lang=True) -> None

    Set 'd'['name'] to the text found in 'name', if found under 'elem'. If
    'with_lang' is 'True', a tuple of ('text', 'lang') is set
    """
    node = elem.find(name)
    if node is not None:
        if with_lang:
            d[name] = (node.text, node.get('lang', ''))
        else:
            d[name] = node.text

def append_icons(d, elem):
    """
    append_icons(d, elem) -> None

    Append any icons found under 'elem' to 'd'
    """
    for iconnode in elem.findall('icon'):
        if 'icon' not in d:
            d['icon'] = []
        if iconnode.get('src'):
            d['icon'].append({'src':iconnode.get('src')})
        # icond = {}
        # set_attrs(icond, iconnode, ('src', 'width', 'height'))

def elem_to_channel(elem):
    """
    elem_to_channel(Element) -> dict

    Convert channel element to dictionary
    """
    d = {'id': elem.get('id'),
         'display-name': []}

    append_text(d, 'display-name', elem)
    append_icons(d, elem)
    append_text(d, 'url', elem, with_lang=False)
    return d

def elem_to_programme(elem):
    """
    elem_to_programme(Element) -> dict

    Convert programme element to dictionary
    """
    d = {'start': elem.get('start'),
         'stop': elem.get('stop'),
         'channel': elem.get('channel'),
         'catchup-id': elem.get('catchup-id','')}

    set_attrs(d, elem, ('catchup-id', 'stop', 'pdc-start', 'vps-start', 'showview',
                        'videoplus', 'clumpidx'))

    append_text(d, 'title', elem)
    append_text(d, 'sub-title', elem)
    append_text(d, 'desc', elem)

    crednode = elem.find('credits')
    if crednode is not None:
        creddict = {}
        # TODO: actor can have a 'role' attribute
        for credtype in ('director', 'actor', 'writer', 'adapter', 'producer',
                         'presenter', 'commentator', 'guest', 'composer',
                         'editor'):
            append_text(creddict, credtype, crednode, with_lang=False)
        d['credits'] = creddict

    set_text(d, 'date', elem, with_lang=False)
    append_text(d, 'category', elem)
    set_text(d, 'language', elem)
    set_text(d, 'orig-language', elem)

    lennode = elem.find('length')
    if lennode is not None:
        lend = {'units': lennode.get('units'),
                'length': lennode.text}
        d['length'] = lend

    append_icons(d, elem)
    append_text(d, 'url', elem, with_lang=False)
    append_text(d, 'country', elem)

    for epnumnode in elem.findall('episode-num'):
        if 'episode-num' not in d:
            d['episode-num'] = []
        d['episode-num'].append((epnumnode.text,
                                 epnumnode.get('system', 'xmltv_ns'),
                                 epnumnode.get('system', 'onscreen')))

    vidnode = elem.find('video')
    if vidnode is not None:
        vidd = {}
        for name in ('present', 'colour'):
            set_boolean(vidd, name, vidnode)
        for videlem in ('aspect', 'quality'):
            venode = vidnode.find(videlem)
            if venode is not None:
                vidd[videlem] = venode.text
        d['video'] = vidd

    audnode = elem.find('audio')
    if audnode is not None:
        audd = {}
        set_boolean(audd, 'present', audnode)
        stereonode = audnode.find('stereo')
        if stereonode is not None:
            audd['stereo'] = stereonode.text
        d['audio'] = audd

    psnode = elem.find('previously-shown')
    if psnode is not None:
        psd = {}
        set_attrs(psd, psnode, ('start', 'channel','catchup-id'))
        d['previously-shown'] = psd

    set_text(d, 'premiere', elem)
    set_text(d, 'last-chance', elem)

    if elem.find('new') is not None:
        d['new'] = True

    for stnode in elem.findall('subtitles'):
        if 'subtitles' not in d:
            d['subtitles'] = []
        std = {}
        set_attrs(std, stnode, ('type',))
        set_text(std, 'language', stnode)
        d['subtitles'].append(std)

    for ratnode in elem.findall('rating'):
        if 'rating' not in d:
            d['rating'] = []
        ratd = {}
        set_attrs(ratd, ratnode, ('system',))
        set_text(ratd, 'value', ratnode, with_lang=False)
        append_icons(ratd, ratnode)
        d['rating'].append(ratd)

    for srnode in elem.findall('star-rating'):
        if 'star-rating' not in d:
            d['star-rating'] = []
        srd = {}
        set_attrs(srd, srnode, ('system',))
        set_text(srd, 'value', srnode, with_lang=False)
        append_icons(srd, srnode)
        d['star-rating'].append(srd)

    for revnode in elem.findall('review'):
        if 'review' not in d:
            d['review'] = []
        rd = {}
        set_attrs(rd, revnode, ('type', 'source', 'reviewer',))
        set_text(rd, 'value', revnode, with_lang=False)
        d['review'].append(rd)

    return d
         
def escape_xml_string(text):
  """Escapes special characters in a string for use in XML."""
  return escape(text)

def read_error(msg, fp, e):
    """madteevee (imports fork, imports.75): a guide that can't be read or
    parsed is written at ERROR, the first time each cause (its class and text)
    comes this session; repeats go to DEBUG (the guide's many loads give one
    line). It was a DEBUG line, so with debug logging off the guide could
    be treated as empty and saved over with no trace. The old attempt to show
    the bad line re-read `fp`, which the failed parse had already read to its
    end, so it never showed anything: dropped. `fp` stays in the signature.
    imports.76: `msg` names the reader (read_guide for every XMLTVS load)."""
    with _READ_ERRORS_LOCK:
        first = _READ_ERRORS.first(loopguard_helpers.describe(e))
    log('%s, the guide could not be read: %s' % (msg, loopguard_helpers.describe(e)),
        xbmc.LOGERROR if first else xbmc.LOGDEBUG)

def _channel_item(elem):
    """madteevee (imports fork, imports.76): one <channel> as read_channels has
    always given it (moved out of read_channels for the streaming reader):
    elem_to_channel, its icon list replaced by the first <icon>'s src; a
    channel without an <icon> gets [] and the ERROR line it always had."""
    channel = elem_to_channel(elem)
    try: channel['icon'] = [{'src': elem.findall('icon')[0].get('src')}]
    except IndexError:
        log("Icon element missing or malformed", xbmc.LOGERROR)
        channel['icon'] = []
    return channel

def _guide_chunks(fp):
    """madteevee (imports fork, imports.76): the bytes of the guide in `fp`, in
    pieces of at most GUIDE_READ_CHUNK, until a piece comes back empty (the end
    of the file; a file Kodi could not open reads as empty). readBytes where
    the object has it (Kodi's xbmcvfs.File, through fileaccess.VFSFile: raw
    bytes, nothing decoded yet), read otherwise (an io.BytesIO). Never a size
    of 0: Kodi's readBytes(0) reads the whole file in one piece."""
    reader = fp.readBytes if hasattr(fp, 'readBytes') else fp.read
    while True:
        chunk = reader(GUIDE_READ_CHUNK)
        if not chunk: return
        yield chunk

def _readGuide(fp, name, wanted=None, sink=None):
    """madteevee (imports fork, imports.76): the guide in file object `fp` read
    in ONE streaming pass: (the <tv> attributes, the channels, the programmes),
    as read_data, read_channels and read_programmes give them; ({}, [], []) for
    an empty file (a missing one reads as empty through Kodi's VFS); None when
    the file can't be read or parsed, with read_error's line under `name`. A
    failure never gives part of the guide: what was read before it is dropped.

    madteevee (imports fork, imports.77): `wanted` (a set of channel ids) and
    `sink` (a callable), for scan_guide. With `wanted`, a programme whose
    channel attribute is not in it is let go without being converted. With
    `sink`, each converted programme is handed to sink(programme) and not
    kept, so the programme list stays empty: the hourly guide check needs only
    each channel's first start and last stop, and it kept every programme
    (about 92 MB of Python data for the box's 44 MB guide) to learn them. Both
    None (every other caller): exactly as before. An exception the sink raises
    is a failure like any other (None, read_error's line).

    Each load read the whole file three times (one parse per read_*), each a
    whole decoded text plus a whole tree at once: about 338 MB at the peak for
    the box's 44 MB guide. Now the bytes come in GUIDE_READ_CHUNK pieces, are
    decoded strictly (incrementally: a letter split across two pieces is joined
    first; bytes that are not UTF-8, or a letter cut off at the end of the
    file, raise, as Kodi's strict File.read refused them before), and are fed
    to a pull parser as text (so the parser reads them as UTF-8, as
    fromstring(text) did); each channel or programme is converted when its end
    tag has been read and then removed from the tree, so the tree never holds
    more than the element being read. A document cut short raises at close().
    Never a plain open(): the add-on's paths include smb and nfs user folders,
    which only Kodi's VFS reads."""
    if not fp: return None
    data, channels, programmes = {}, [], []
    stack = []   # the open elements, the root first

    def _take(parser):
        # read_events raises a parse error that feed() queued.
        for event, elem in parser.read_events():
            if event == 'start':
                if not stack: set_attrs(data, elem, HEADER_ATTRS)
                stack.append(elem)
                continue
            stack.pop()
            if len(stack) == 1:   # a direct child of the root is complete: converted, then let go
                if elem.tag == 'programme':
                    # imports.77: a programme of a channel not asked for is let go unconverted
                    if wanted is None or elem.get('channel') in wanted:
                        if sink is None: programmes.append(elem_to_programme(elem))
                        else:            sink(elem_to_programme(elem))
                elif elem.tag == 'channel':   channels.append(_channel_item(elem))
                stack[0].remove(elem)

    try:
        decoder = codecs.getincrementaldecoder(locale)('strict')
        parser  = XMLPullParser(events=('start', 'end'))
        empty   = True
        for chunk in _guide_chunks(fp):
            empty = False
            text  = decoder.decode(chunk)   # bytes only: a text-mode file's str raises TypeError (unreadable)
            if text: parser.feed(text)
            _take(parser)
        if empty: return {}, [], []
        text = decoder.decode(b'', final=True)   # a letter cut off at the end raises here
        if text: parser.feed(text)
        parser.close()                           # a document cut short raises here
        _take(parser)
        return data, channels, programmes
    except Exception as e:
        read_error(name, fp, e)
        return None

def read_guide(fp=None):
    """
    read_guide(fp=None) -> (dict, list, list)

    madteevee (imports fork, imports.76): the <tv> attributes, the channel
    dictionaries and the programme dictionaries of the guide in file object
    'fp', read in one pass (_readGuide). ({}, [], []) for an empty file; None
    when it can't be read or parsed (the ERROR line names read_guide).
    XMLTVS.loadGuide's one read of a load.
    """
    return _readGuide(fp, 'read_guide')

def scan_guide(fp, wanted, sink):
    """
    scan_guide(fp, wanted, sink) -> True or None

    madteevee (imports fork, imports.77): one streaming pass over the guide in
    file object 'fp' (_readGuide) that keeps no programme: each programme of a
    channel in `wanted` (a set of channel ids) is converted and handed to
    sink(programme); the others are let go unconverted. True when the file was
    read (an empty or missing file counts: nothing is handed on); None when it
    can't be read or parsed, or the sink raised (the ERROR line names
    scan_guide). XMLTVS.scanStopTimes's read: the hourly guide check.
    """
    return None if _readGuide(fp, 'scan_guide', wanted, sink) is None else True

def read_data(fp=None, tree=None):
    """
    read_data(fp=None, tree=None) -> dict

    Get the source and other info from file object fp or the ElementTree
    'tree'

    madteevee (imports fork, imports.75): an empty file (a missing one reads
    as empty through Kodi's VFS) gives {}; a file that can't be read or
    parsed gives None (it gave {}, the same answer as an empty file, so a
    broken guide was taken for an empty one).
    imports.76: one streaming pass over the whole guide (_readGuide); `tree`
    is not used (no caller passes one). XMLTVS no longer calls this: its
    loads read the guide once with read_guide, and its header is always made
    fresh (XMLTVS.loadData).
    """
    read = _readGuide(fp, 'read_data')
    return None if read is None else read[0]

def read_channels(fp=None, tree=None):
    """
    read_channels(fp=None, tree=None) -> list

    Return a list of channel dictionaries from file object 'fp' or the
    ElementTree 'tree'

    imports.75: [] for an empty file; None when it can't be read or parsed
    (see read_data). imports.76: a thin wrapper of _readGuide.
    """
    read = _readGuide(fp, 'read_channels')
    return None if read is None else read[1]

def read_programmes(fp=None, tree=None):
    """
    read_programmes(fp=None, tree=None) -> list

    Return a list of programme dictionaries from file object 'fp' or the
    ElementTree 'tree'

    imports.75: [] for an empty file; None when it can't be read or parsed
    (see read_data). imports.76: a thin wrapper of _readGuide.
    """
    read = _readGuide(fp, 'read_programmes')
    return None if read is None else read[2]
            
def parseExternalSource(source, channel_id_filter=None, log_callback=None, strict=False):
    """
    Streaming-parse an external XMLTV source for live-import use.

    source            : bytes, str (file path), or file-like object with .read()
    channel_id_filter : optional set/iterable of XMLTV channel ids; programmes
                        whose `channel=` is not in this set are skipped (saves
                        memory when most of the source's channels aren't needed)
    log_callback      : optional callable(msg) for diagnostic logging
    strict            : imports.59 -- False (default) is the lenient live-import
                        behaviour: empty input yields nothing and a broken or
                        truncated document yields what was read before the
                        error, both without raising. True raises ParseError for
                        empty input and re-raises the ParseError of a broken or
                        truncated document, so the caller can tell a half-
                        written file from a complete one (a playlist add-on's
                        guide export, rewritten in place, whose replay links
                        must never be replaced by a partial read).

    Yields (kind, dict) tuples where kind is 'channel' or 'programme'.
    Auto-detects gzip via magic bytes (`b'\\x1f\\x8b'`) — not URL extension or
    Content-Type, since `requests` auto-decompresses transit gzip but file-format
    `.xml.gz` arrives verbatim. Memory-bounded: each element is yielded as a dict
    then `.clear()`'d so the underlying ElementTree never grows unbounded
    (Python iterparse memory-management pattern; see plan I5).
    """
    import gzip
    import io
    from xml.etree.ElementTree import iterparse, ParseError

    def _log(msg):
        if log_callback: log_callback(msg)

    # Normalize source to bytes so we can sniff magic bytes uniformly.
    if isinstance(source, bytes):
        data = source
    elif isinstance(source, str):
        try:
            with open(source, 'rb') as f:
                data = f.read()
        except (IOError, OSError) as e:
            _log('parseExternalSource, file open failed: %s' % e)
            if strict:
                raise
            return
    elif hasattr(source, 'read'):
        data = source.read()
        if isinstance(data, str):
            data = data.encode('utf-8')
    else:
        raise TypeError('parseExternalSource: source must be bytes, str path, or file-like')

    if not data:
        _log('parseExternalSource, empty source')
        if strict:
            raise ParseError('empty file')
        return

    # Magic-byte gzip detection — authoritative; not URL extension or Content-Type.
    if len(data) >= 2 and data[:2] == b'\x1f\x8b':
        _log('parseExternalSource, detected gzip; decompressing on-the-fly')
        stream = gzip.GzipFile(fileobj=io.BytesIO(data), mode='rb')
    else:
        stream = io.BytesIO(data)

    if channel_id_filter is not None and not isinstance(channel_id_filter, (set, frozenset)):
        channel_id_filter = set(channel_id_filter)

    try:
        for event, elem in iterparse(stream, events=('end',)):
            if elem.tag == 'channel':
                ch = elem_to_channel(elem)
                # Match read_channels:114-124 icon handling.
                icons = elem.findall('icon')
                if icons:
                    ch['icon'] = [{'src': i.get('src')} for i in icons if i.get('src')]
                else:
                    ch['icon'] = []
                yield ('channel', ch)
                elem.clear()
            elif elem.tag == 'programme':
                if channel_id_filter is None or elem.get('channel') in channel_id_filter:
                    yield ('programme', elem_to_programme(elem))
                elem.clear()  # clear regardless of filter to keep tree small
    except ParseError as e:
        _log('parseExternalSource, ParseError: %s' % e)
        if strict:
            raise
        return


def indent(elem, level=0):
    """
    Indent XML for pretty printing
    """
    i = "\n" + level*"  "
    if len(elem):
        if not elem.text or not elem.text.strip():
            elem.text = i + "  "
        if not elem.tail or not elem.tail.strip():
            elem.tail = i
        for elem in elem:
            indent(elem, level+1)
        if not elem.tail or not elem.tail.strip():
            elem.tail = i
    else:
        if level and (not elem.tail or not elem.tail.strip()):
            elem.tail = i

class Writer:
    """
    A class for generating XMLTV data

    **All strings passed to this class must be Unicode, except for dictionary
    keys**
    """
    def __init__(self, encoding=locale, date=None,
                 source_info_url=None, source_info_name=None,
                 generator_info_url=None, generator_info_name=None):
        """
        Arguments:

          'encoding' -- The text encoding that will be used.
                        *Defaults to 'UTF-8'*

          'date' -- The date this data was generated. *Optional*

          'source-info-url' -- A URL for information about the source of the
                               data. *Optional*

          'source-info-name' -- A human readable description of
                                'source-info-url'. *Optional*

          'generator-info-url' -- A URL for information about the program
                                  that is generating the XMLTV document.
                                  *Optional*

          'generator-info-name' -- A human readable description of
                                   'generator-info-url'. *Optional*

        """
        self.data = {'date': date,
                     'source-info-url': source_info_url,
                     'source-info-name': source_info_name,
                     'generator-info-url': generator_info_url,
                     'generator-info-name': generator_info_name}

        self.root = Element('tv')
        for attr in self.data:
            if self.data[attr]:
                self.root.set(attr, _xml_text(self.data[attr]))   # imports.75: see _XML_ILLEGAL

    def setattr(self, node, attr, value):
        """
        setattr(node, attr, value) -> None

        Set 'attr' in 'node' to 'value'
        """
        # imports.59: leave out a None value and write any other non-text
        # value as text. ElementTree accepts both at set() time but raises
        # when the whole document is serialised, so one programme with a
        # None/int catchup-id or stop used to make render_xmltv replace the
        # entire guide with an empty '<tv/>'. Text values are unchanged.
        # imports.75: minus the characters XML forbids (_XML_ILLEGAL).
        if value is None:
            return
        if not isinstance(value, str):
            value = str(value)
        node.set(attr, _xml_text(value))

    def settext(self, node, text, with_lang=True):
        """
        settext(node, text) -> None

        Set 'node's text content to 'text'
        """
        # imports.75: texts and their lang without the characters XML forbids
        # (_XML_ILLEGAL); a value that is not text is left to ElementTree, as
        # before.
        if with_lang:
            if text[0] == None:
                node.text = ''
            else:
                node.text = _xml_text(text[0])
            if text[1]:
                node.set('lang', _xml_text(text[1]))
        else:
            if text == None:
                node.text = ''
            else:
                node.text = _xml_text(text)

    def seticons(self, node, icons):
        """
        seticon(node, icons) -> None

        Create 'icons' under 'node'
        """
        for icon in icons:
            if 'src' not in icon:
                raise ValueError("'icon' element requires 'src' attribute")
            i = SubElement(node, 'icon')
            for attr in ('src', 'width', 'height'):
                if attr in icon:
                    self.setattr(i, attr, icon[attr])


    def set_zero_ormore(self, programme, element, p):
        """
        set_zero_ormore(programme, element, p) -> None

        Add nodes under p for the element 'element', which occurs zero
        or more times with PCDATA and a 'lang' attribute
        """
        if element in programme:
            for item in programme[element]:
                e = SubElement(p, element)
                self.settext(e, item)

    def set_zero_orone(self, programme, element, p):
        """
        set_zero_ormore(programme, element, p) -> None

        Add nodes under p for the element 'element', which occurs zero
        times or once with PCDATA and a 'lang' attribute
        """
        if element in programme:
            e = SubElement(p, element)
            self.settext(e, programme[element])


    def addProgramme(self, programme):
        """
        Add a single XMLTV 'programme'

        Arguments:

          'programme' -- A dict representing XMLTV data
        """
        # imports.59: build the <programme> detached and attach it to the
        # document only once it is complete (end of this method). It used to
        # be created with SubElement(self.root, ...), so a programme that
        # failed half-way (no title, a bad icon...) left a half-written
        # element in the guide. `prog` keeps the element itself.
        # madteevee (imports fork, imports.76): `p` is no longer re-bound in
        # the audio block below (F7): its <present> has a name of its own, so
        # previously-shown, premiere, new, subtitles, rating, star-rating and
        # review stay children of <programme>. Data without an audio <present>
        # (the box's guide holds none) renders byte-identical.
        prog = Element('programme')
        p = prog

        # programme attributes
        for attr in ('start', 'channel'):
            # imports.59: a None value counts as missing -- setattr leaves
            # None out, which would otherwise write a programme without it.
            if programme.get(attr) is not None:
                self.setattr(p, attr, programme[attr])
            else:
                raise ValueError("'programme' must contain '%s' attribute" % attr)

        for attr in ('catchup-id', 'stop', 'pdc-start', 'vps-start', 'showview', 'videoplus', 'clumpidx'):
            if attr in programme:
                self.setattr(p, attr, programme[attr])

        for title in programme['title']:
            t = SubElement(p, 'title')
            self.settext(t, title)

        # Sub-title and description
        for element in ('sub-title', 'desc'):
            self.set_zero_ormore(programme, element, p)

        # Credits
        if 'credits' in programme:
            c = SubElement(p, 'credits')
            for credtype in ('director', 'actor', 'writer', 'adapter',
                             'producer', 'presenter', 'commentator', 'guest'):
                if credtype in programme['credits']:
                    for name in programme['credits'][credtype]:
                        cred = SubElement(c, credtype)
                        self.settext(cred, name, with_lang=False)

        # Date
        if 'date' in programme:
            d = SubElement(p, 'date')
            self.settext(d, programme['date'], with_lang=False)

        # Category
        self.set_zero_ormore(programme, 'category', p)

        # Language and original language
        for element in ('language', 'orig-language'):
            self.set_zero_orone(programme, element, p)

        # Length
        if 'length' in programme:
            l = SubElement(p, 'length')
            self.setattr(l, 'units', programme['length']['units'])
            self.settext(l, programme['length']['length'], with_lang=False)

        # Icon
        if 'icon' in programme:
            self.seticons(p, programme['icon'])

        # URL
        if 'url' in programme:
            for url in programme['url']:
                u = SubElement(p, 'url')
                self.settext(u, url, with_lang=False)

        # Country
        self.set_zero_ormore(programme, 'country', p)

        # Episode-num
        if 'episode-num' in programme:
            for epnum in programme['episode-num']:
                e = SubElement(p, 'episode-num')
                self.setattr(e, 'system', epnum[1])
                self.settext(e, epnum[0], with_lang=False)

        # Video details
        if 'video' in programme:
            e = SubElement(p, 'video')
            for videlem in ('aspect', 'quality'):
                if videlem in programme['video']:
                    v = SubElement(e, videlem)
                    self.settext(v, programme['video'][videlem], with_lang=False)
            for attr in ('present', 'colour'):
                if attr in programme['video']:
                    a = SubElement(e, attr)
                    if programme['video'][attr]:
                        self.settext(a, 'yes', with_lang=False)
                    else:
                        self.settext(a, 'no', with_lang=False)

        # Audio details
        if 'audio' in programme:
            a = SubElement(p, 'audio')
            if 'stereo' in programme['audio']:
                s = SubElement(a, 'stereo')
                self.settext(s, programme['audio']['stereo'], with_lang=False)
            if 'present' in programme['audio']:
                # imports.76 (F7): its own name; it was `p`, and every element
                # after this block went inside <present>.
                pres = SubElement(a, 'present')
                if programme['audio']['present']:
                    self.settext(pres, 'yes', with_lang=False)
                else:
                    self.settext(pres, 'no', with_lang=False)

        # Previously shown
        if 'previously-shown' in programme:
            ps = SubElement(p, 'previously-shown')
            for attr in ('start', 'channel'):
                if attr in programme['previously-shown']:
                    self.setattr(ps, attr, programme['previously-shown'][attr])

        # Premiere / last chance
        for element in ('premiere', 'last-chance'):
            self.set_zero_orone(programme, element, p)

        # New
        if 'new' in programme:
            n = SubElement(p, 'new')

        # Subtitles
        if 'subtitles' in programme:
            for subtitles in programme['subtitles']:
                s = SubElement(p, 'subtitles')
                if 'type' in subtitles:
                    self.setattr(s, 'type', subtitles['type'])
                if 'language' in subtitles:
                    l = SubElement(s, 'language')
                    self.settext(l, subtitles['language'])

        # Rating
        if 'rating' in programme:
            for rating in programme['rating']:
                r = SubElement(p, 'rating')
                if 'system' in rating:
                    self.setattr(r, 'system', rating['system'])
                v = SubElement(r, 'value')
                self.settext(v, rating['value'], with_lang=False)
                if 'icon' in rating:
                    self.seticons(r, rating['icon'])

        # Star rating
        if 'star-rating' in programme:
            for star_rating in programme['star-rating']:
                sr = SubElement(p, 'star-rating')
                if 'system' in star_rating:
                    self.setattr(sr, 'system', star_rating['system'])
                v = SubElement(sr, 'value')
                self.settext(v, star_rating['value'], with_lang=False)
                if 'icon' in star_rating:
                    self.seticons(sr, star_rating['icon'])

        # Review
        if 'review' in programme:
            for review in programme['review']:
                r = SubElement(p, 'review')
                for attr in ('type', 'source', 'reviewer'):
                    if attr in review:
                        self.setattr(r, attr, review[attr])
                v = SubElement(r, 'value')
                self.settext(v, review['value'], with_lang=False)

        self.root.append(prog)

    def addChannel(self, channel):
        """
        add a single XMLTV 'channel'

        Arguments:

          'channel' -- A dict representing XMLTV data
        """
        # imports.59: same as addProgramme -- built detached, attached only
        # once complete, so a channel that fails half-way leaves nothing.
        c = Element('channel')
        if channel['id'] is None:
            raise ValueError("'channel' must contain 'id' attribute")
        self.setattr(c, 'id', channel['id'])

        # Display Name
        for display_name in channel['display-name']:
            dn = SubElement(c, 'display-name')
            self.settext(dn, display_name)

        # Icon
        if 'icon' in channel:
            self.seticons(c, channel['icon'])

        # URL
        if 'url' in channel:
            for url in channel['url']:
                u = SubElement(c, 'url')
                self.settext(u, url, with_lang=False)

        self.root.append(c)

    def write(self, file, pretty_print=False):
        """
        write(file, pretty_print=False) -> None

        Write XML to filename of file object in 'file'. If pretty_print is
        True, the XML will contain whitespace to make it human-readable.
        """
        if pretty_print:
            indent(self.root)
        et = ElementTree(self.root)
        et.write(file, encoding=locale, xml_declaration=True)