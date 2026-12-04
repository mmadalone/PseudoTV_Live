# -*- coding: utf-8 -*-
"""Synchronous M3U + XMLTV render-and-write helper (imports.33).

`renderCleanedFiles()` instantiates fresh M3U + XMLTVS, which triggers
`cleanSelf`-on-load — the canonical cross-reference layer that drops any
channel from `pseudotv.m3u` / `pseudotv.xml` whose id is no longer in
`channels.json` OR whose `enabled` flag is False (imports.33 tightened
the predicate; see m3u.py:_verify and xmltvs.py:cleanSelf). The cleaned
in-memory state is then rendered via the module-level renderers and
written atomically.

Mirrors `tasks.chkImports` (tasks.py:709-727) — same pattern, factored
out so HTTP handlers (server.py /channels/edit.json on disable,
server.py /channels/delete.json) can reuse it without duplicating
the boilerplate.

Function-local imports keep this module cheap to load in test
contexts (tests can monkeypatch sys.modules['m3u'] / sys.modules[
'xmltvs'] / sys.modules['renderers'] BEFORE the first call). At
runtime, by the time renderCleanedFiles is reached, all three
modules are already loaded (m3u/xmltvs/renderers are pulled in
during addon startup via globals/tasks).

madteevee (imports fork, imports.75): a file whose copy could not be read
(M3U / XMLTVS `loadFailed`) is not written: the copy holds none of the
file's content, and writing it would take every channel (or every guide,
with the kept replay history) off the TV. One ERROR per refused file. The
guide is written with its own size limit (renderers.GUIDE_SIZE_LIMIT), and
the results are write_atomic's real ones.
"""


def renderCleanedFiles():
    """Load M3U + XMLTV with cleanSelf-on-load, render, write_atomic.

    Returns (m3u_written, xml_written) tuple — both bool. False
    indicates nothing was written to that file and its disk content was
    preserved: the refuse-empty guard fired (render_m3u / render_xmltv
    returned None for empty input), the file could not be read when it
    was loaded (imports.75), or write_atomic refused or failed (imports.75;
    it says why at ERROR).
    """
    from m3u        import M3U
    from xmltvs     import XMLTVS
    from renderers  import render_m3u, render_xmltv, write_atomic, GUIDE_SIZE_LIMIT
    from globals    import M3UFLEPATH, XMLTVFLEPATH
    from logger     import log   # imports.75: the refusal lines
    import xbmc

    m3u   = M3U(writable=False)
    xmltv = XMLTVS(writable=False, m3u=m3u)

    # imports.42: pass channel_count for write_atomic's circuit-breaker
    # + LOGINFO size message. Counts match each renderer's own iteration
    # (render_m3u line 134-137; render_xmltv line 271).
    station_count = (len(m3u.M3UDATA.get('stations')   or [])
                   + len(m3u.M3UDATA.get('recordings') or []))
    channel_count = (len(xmltv.XMLTVDATA.get('channels')   or [])
                   + len(xmltv.XMLTVDATA.get('recordings') or []))

    m3u_written = False
    if getattr(m3u, 'loadFailed', False):
        log('renderCleanedFiles, %s not written: it could not be read; kept as it is' % (M3UFLEPATH,), xbmc.LOGERROR)
    else:
        _m3u = render_m3u(m3u.M3UDATA)
        if _m3u is not None:
            m3u_written = bool(write_atomic(M3UFLEPATH, _m3u, channel_count=station_count))

    xml_written = False
    if getattr(xmltv, 'loadFailed', False):
        log('renderCleanedFiles, %s not written: it could not be read; kept as it is' % (XMLTVFLEPATH,), xbmc.LOGERROR)
    else:
        _xml = render_xmltv(xmltv.XMLTVDATA)
        if _xml is not None:
            xml_written = bool(write_atomic(XMLTVFLEPATH, _xml, channel_count=channel_count,
                                            size_limit=GUIDE_SIZE_LIMIT))

    return m3u_written, xml_written
