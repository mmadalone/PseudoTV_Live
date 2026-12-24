#   Copyright (C) 2025 Lunatixz
#
# This file is part of PseudoTV Live.
#
# PseudoTV Live is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# PseudoTV Live is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with PseudoTV Live.  If not, see <http://www.gnu.org/licenses/>.

# -*- coding: utf-8 -*-

# madteevee (imports fork, imports.82): the address of a Custom (PseudoTV) channel in Kodi.
#
# Kodi knows a TV channel as pvr://channels/tv/<group>@<n>/<instance>@<add-on>_<number>.pvr
# (Kodi PVRChannelsPath.cpp), and IPTV Simple makes the number from the channel's name and its
# link (Channels.cpp GenerateChannelId; no playlist tag overrides it). So a renamed channel gets a
# new address and the old one is gone. Player remembers the address from the tune and uses it to
# start the next show; on 2026-12-24 a channel renamed while it played never started its next show
# ("Error filling PVR item details" in Kodi's log, nothing sent to Python).
#
# current() checks an address against the channels Kodi has now. Pure: no Kodi imports, no I/O (the
# caller passes the two reads), Python 3.8 syntax, the same pattern as restart_helpers.py.
import re

from restart_helpers import custom_chid

SAME  = 'same'     # use the address as it is (it exists, isn't a TV channel's, or Kodi didn't say)
MOVED = 'moved'    # the channel has another address now: the one returned
GONE  = 'gone'     # neither the address nor the channel is in Kodi (removed, switched off)

_CHANNEL = re.compile(r'^(pvr://channels/tv/[^/]+/[^/]+_)(\d+)(\.pvr)$')


def channel_uid(address):
    """The channel's number in a TV channel's address, else None."""
    found = _CHANNEL.match(address) if isinstance(address, str) else None
    return int(found.group(2)) if found else None


def with_uid(address, uid):
    """The same address (its group and IPTV Simple instance) for another channel number."""
    return _CHANNEL.sub(lambda found: '%s%d%s' % (found.group(1), uid, found.group(3)), address)


def find_uid(channels, chid, decode_plot):
    """The number of the Custom channel with that permanent id, else None. channels: PVR.GetChannels
    rows (uniqueid, broadcastnow, broadcastnext). The id is read from the guide entries' hidden
    payload, never matched by name: two channels may have one name, and the name is what changed."""
    for channel in channels or []:
        if not isinstance(channel, dict) or not channel.get('uniqueid'): continue
        for key in ('broadcastnow', 'broadcastnext'):
            plot = (channel.get(key) or {}).get('plot') or ''
            if custom_chid(decode_plot(plot)) == chid: return channel['uniqueid']
    return None


def current(address, chid, read_uids, read_guide, decode_plot):
    """(address to use, SAME / MOVED / GONE) for the channel with that permanent id.
    read_uids() and read_guide() give PVR.GetChannels rows: numbers only (every show change), and
    with the guide entries (only when the address is missing). A read without rows says nothing
    about the channel, so the address stays as it is."""
    uid = channel_uid(address)
    if uid is None or not chid or not isinstance(chid, str): return address, SAME
    uids = [row.get('uniqueid') for row in read_uids() or []]
    if not uids or uid in uids: return address, SAME
    channels = read_guide()
    if not channels: return address, SAME
    new = find_uid(channels, chid, decode_plot)
    if new is None: return address, GONE
    return with_uid(address, new), MOVED
