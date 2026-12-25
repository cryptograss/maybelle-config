"""Process completed ReleaseDraft pages into Release pages.

Queries the ReleaseDraft namespace (3006) for drafts that have been
finalized (pinned to IPFS). For each one that doesn't already have a
corresponding Release page, creates it.

The edit summary of the finalization edit contains the CID
(e.g. "Finalized: pinned to IPFS as bafybeif..."), which is the
primary way we discover the CID for a completed draft.

This module is the sole creator of Release pages — browser JS and
Special pages only create ReleaseDraft pages.
"""

import json
import logging
import urllib.request
import urllib.parse
import re
from typing import Optional

import yaml

from .wiki_client import WikiClientProtocol, SaveResult

logger = logging.getLogger(__name__)


NS_RELEASEDRAFT = 3006


# -- Draft type classes --
# Each draft type knows how to build its own Release page YAML.
# The type field is set by whichever Special page or bot created the draft:
#   Special:DeliverRecord       → type: record
#   Special:DeliverOtherContent → type: other
#   Special:DeliverVideo        → type: video
#   Blue Railroad bot           → type: blue-railroad


class DraftType:
    """Base class for draft type handlers."""

    name: str = 'unknown'

    def build_release(self, draft_data: dict) -> dict:
        """Build Release page fields from draft data. Override in subclasses."""
        return {}


class RecordDraft(DraftType):
    """Album, EP, single — any collection of tracks."""

    name = 'record'

    def build_release(self, draft_data: dict) -> dict:
        release = {}
        album = draft_data.get('album', {})
        artist = album.get('artist', '')
        title = album.get('title', '')
        version = album.get('version', '')

        full_title = f"{artist} - {title}" if artist and title else title or ''
        if version:
            full_title += f" ({version})"

        if full_title:
            release['title'] = full_title
        if album.get('description'):
            release['description'] = album['description']

        return release


class BlueRailroadDraft(DraftType):
    """Video from a Blue Railroad exercise submission.

    Created by Special:DeliverBlueRailroad or the on-chain submission bot.
    Content block contains exercise, venue, recorder, notes, participants.
    """

    name = 'blue-railroad'

    def build_release(self, draft_data: dict) -> dict:
        release = {}
        content = draft_data.get('content', {})

        exercise = content.get('exercise', '')
        if exercise:
            release['title'] = exercise
        elif draft_data.get('submission_id'):
            release['title'] = f"Blue Railroad Submission {draft_data['submission_id']}"

        release['file_type'] = content.get('file_type', 'video')

        if content.get('venue'):
            release['venue'] = content['venue']
        if content.get('recorder'):
            release['recorder'] = content['recorder']
        if content.get('notes'):
            release['description'] = content['notes']
        if content.get('participants'):
            release['participants'] = content['participants']
        if draft_data.get('submission_id'):
            release['submission_id'] = draft_data['submission_id']

        return release


class ContentDraft(DraftType):
    """Base for draft types that store metadata in a content block."""

    def build_release(self, draft_data: dict) -> dict:
        release = {}
        content = draft_data.get('content', {})
        if content.get('title'):
            release['title'] = content['title']
        if content.get('description'):
            release['description'] = content['description']
        if content.get('file_type'):
            release['file_type'] = content['file_type']
        return release


class OtherDraft(ContentDraft):
    """Catch-all for uploads that aren't records or Blue Railroad submissions."""

    name = 'other'

    def build_release(self, draft_data: dict) -> dict:
        release = super().build_release(draft_data)
        content = draft_data.get('content', {})
        if content.get('subsequent_to'):
            release['subsequent_to'] = content['subsequent_to']
        return release


class VideoDraft(ContentDraft):
    """Video upload with venue and performer metadata, and, from magenta's drop-off, its night (a show's id in the
    connectome, like arthel:show:0-15735471), who filmed it, and the address it came from."""

    name = 'video'

    def build_release(self, draft_data: dict) -> dict:
        release = super().build_release(draft_data)
        content = draft_data.get('content', {})
        if content.get('venue'):
            release['venue'] = content['venue']
        if content.get('performers'):
            release['performers'] = content['performers']
        for key in ('show', 'filmed_by', 'source_url'):
            if content.get(key):
                release[key] = content[key]
        return release


DRAFT_TYPES: dict[str, DraftType] = {
    'record': RecordDraft(),
    'album': RecordDraft(),  # legacy alias
    'blue-railroad': BlueRailroadDraft(),
    'video': VideoDraft(),
    'other': OtherDraft(),
    'content': OtherDraft(),  # legacy alias
}


def get_draft_handler(draft_data: dict) -> DraftType:
    """Get the appropriate handler for a draft's type."""
    type_name = draft_data.get('type', 'other')
    return DRAFT_TYPES.get(type_name, OtherDraft())


def fetch_release_drafts(wiki) -> list[dict]:
    """Fetch all ReleaseDraft pages and their content.

    Returns list of dicts with 'title' and 'data' (parsed YAML).
    """
    api_url = f"{wiki.api_url}?action=query&list=allpages&apnamespace={NS_RELEASEDRAFT}&aplimit=500&format=json"

    try:
        with urllib.request.urlopen(api_url, timeout=30) as response:
            result = json.loads(response.read().decode('utf-8'))
    except Exception as e:
        logger.warning("Failed to query ReleaseDraft pages: %s", e)
        return []

    all_pages = result.get('query', {}).get('allpages', [])
    logger.info("  Found %d ReleaseDraft page(s)", len(all_pages))

    drafts = []
    content_calls = 0
    for page_info in all_pages:
        title = page_info['title']
        content = wiki.get_page_content(title)
        content_calls += 1
        if not content:
            continue

        try:
            data = yaml.safe_load(content)
            if not isinstance(data, dict):
                logger.warning("  %s: YAML parsed but not a dict, skipping", title)
                continue
        except yaml.YAMLError as e:
            logger.warning("  %s: invalid YAML, skipping: %s", title, e)
            continue

        drafts.append({
            'title': title,
            'data': data,
        })

    logger.info("  ReleaseDraft API calls: 1 allpages + %d content = %d total", content_calls, 1 + content_calls)

    return drafts


def find_cid_from_history(wiki, page_title: str) -> Optional[str]:
    """Try to find a CID from the page's edit history.

    Looks for edit summaries like "Finalized: pinned to IPFS as bafybeif..."
    or "Transcoding submitted: job coconut-..."
    """
    # Use the revisions API to get recent edit summaries
    encoded_title = urllib.parse.quote(page_title)
    url = (
        f"{wiki.api_url}?action=query&titles={encoded_title}"
        f"&prop=revisions&rvprop=comment&rvlimit=10&format=json"
    )

    try:
        with urllib.request.urlopen(url, timeout=30) as response:
            data = json.loads(response.read().decode('utf-8'))
    except Exception:
        return None

    pages = data.get('query', {}).get('pages', {})
    for page_data in pages.values():
        revisions = page_data.get('revisions', [])
        for rev in revisions:
            comment = rev.get('comment', '')
            # Match "Finalized: pinned to IPFS as {cid}"
            match = re.search(r'pinned to IPFS as (\S+)', comment)
            if match:
                return match.group(1)

    return None


def cid_from_draft(data: dict) -> Optional[str]:
    """The CID a finalized draft carries in its own YAML (final_cid), if it says it's finalized.

    The history's edit summary was the only place this bot looked, and a summary is easy to lose: on
    21 Nov delivery-kid's own write failed (a lapsed wiki session) and the edit that put final_cid on
    ReleaseDraft:21408374… by hand had no summary, so a pinned video got no Release page. The YAML is
    what both delivery-kid and the draft page write; the summary stays as the fallback.
    """
    if not isinstance(data, dict) or data.get('status') != 'finalized':
        return None
    cid = data.get('final_cid')
    return cid.strip() if isinstance(cid, str) and cid.strip() else None


IPFS_GATEWAY = 'https://ipfs.delivery-kid.pickipedia.xyz/ipfs'


def fetch_ipfs_metadata(cid: str) -> Optional[dict]:
    """Fetch metadata.json from an IPFS CID (directory pin).

    Returns parsed dict or None if not found / not a directory pin.
    """
    url = f"{IPFS_GATEWAY}/{cid}/metadata.json"
    try:
        req = urllib.request.Request(url, headers={'User-Agent': 'BlueRailroadBot/1.0'})
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode('utf-8'))
    except Exception:
        return None


def build_release_from_draft(draft_data: dict, cid: Optional[str] = None) -> str:
    """Build Release page YAML from a ReleaseDraft's data.

    If cid is provided, also fetches metadata.json from IPFS to include
    transcode details and other pin-time metadata.
    """
    handler = get_draft_handler(draft_data)
    release = handler.build_release(draft_data)

    release['release_type'] = handler.name

    if draft_data.get('blockheight'):
        release['blockheight'] = draft_data['blockheight']
    if draft_data.get('upload_blockheight'):
        release['upload_blockheight'] = draft_data['upload_blockheight']

    # Pull file_type and file_size from the files array if not already set
    files = draft_data.get('files', [])
    if files and not release.get('file_type'):
        first_file = files[0]
        media_type = first_file.get('media_type', '')
        fmt = first_file.get('format', '')
        if media_type and fmt:
            release['file_type'] = f"{media_type}/{fmt.lower()}"
        elif media_type:
            release['file_type'] = media_type
    if files and not release.get('file_size'):
        size = files[0].get('size_bytes')
        if size:
            release['file_size'] = int(size)

    release['pinned_on'] = ['delivery-kid']

    # Fetch IPFS metadata.json for transcode details
    if cid:
        ipfs_meta = fetch_ipfs_metadata(cid)
        if ipfs_meta:
            if ipfs_meta.get('transcode'):
                release['transcode'] = ipfs_meta['transcode']
            if ipfs_meta.get('uploaded_by') and not release.get('uploaded_by'):
                release['uploaded_by'] = ipfs_meta['uploaded_by']
            if ipfs_meta.get('created_at') and not release.get('created_at'):
                release['created_at'] = ipfs_meta['created_at']

    return yaml.dump(release, default_flow_style=False, allow_unicode=True)


def process_release_drafts(
    wiki: WikiClientProtocol,
) -> list[SaveResult]:
    """Process completed ReleaseDraft pages into Release pages.

    For each ReleaseDraft:
    1. Take the CID from the draft's final_cid, or else from its edit history
    2. If CID found and no Release:{CID} page exists, create it
    3. Skip drafts that haven't been finalized yet

    Returns list of SaveResult for Release pages created/enriched.
    """
    results = []

    drafts = fetch_release_drafts(wiki)

    no_cid = 0
    already_exist = 0
    created = 0
    errors = 0
    for draft in drafts:
        title = draft['title']
        data = draft['data']

        cid = cid_from_draft(data) or find_cid_from_history(wiki, title)

        if not cid:
            no_cid += 1
            continue

        release_title = f"Release:{cid}"

        if wiki.page_exists(release_title):
            already_exist += 1
            results.append(SaveResult(release_title, 'unchanged', 'Already exists'))
            continue

        release_yaml = build_release_from_draft(data, cid=cid)

        handler = get_draft_handler(data)
        summary = f"Release created from {handler.name} draft (via bot)"
        result = wiki.save_page(release_title, release_yaml, summary)
        results.append(result)

        if result.action == 'created':
            created += 1
            logger.info("  Created release from draft: %s", release_title)
        elif result.action == 'error':
            errors += 1
            logger.error("  ERROR creating release from draft: %s", result.message)

    logger.info("  %d drafts: %d no CID, %d already have releases, %d created, %d errors",
                len(drafts), no_cid, already_exist, created, errors)

    return results
