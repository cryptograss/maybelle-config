/**
 * delivery-kid's catalog: what its front end shows, made from PickiPedia's
 * Release pages.
 *
 * Skyler and Justin, #general and #uploads-and-embeds, 11 Dec 2026: "a place
 * where you can easily see all the videos and the audio and everything
 * that's recently uploaded to delivery-kid ... rather than having to look up
 * where those videos are on pickipedia individually or go hunting for them."
 *
 * A Release page is YAML, titled by its CID, and it is the only place that
 * says what a pin is called, who sent it and when. So the catalog is those
 * pages, read whole. Everything in this file is a pure function of them:
 * nothing here touches the network or the page, which is what lets
 * tests/catalog.test.mjs hold it to real Release pages.
 */

import { BACON, GATEWAY, RABBITHOLE, WIKI } from './config.js';

/** MediaWiki capitalises a title's first letter; a base32 CID (bafy…) is lowercase, a Qm… one is case-sensitive. */
export function normalCid( cid ) {
	cid = String( cid || '' ).trim().replace( / /g, '_' );
	return /^b/i.test( cid ) ? cid.toLowerCase() : cid;
}

/** 'Release:<cid>' is a release; 'Release:<cid>/captions' is something of one: {cid, sub}. Null for any other title. */
export function releaseTitle( title ) {
	const m = /^Release:([^/]+)(?:\/(.+))?$/.exec( String( title || '' ) );
	return m ? { cid: normalCid( m[ 1 ] ), sub: m[ 2 ] || null } : null;
}

const lower = ( v ) => String( v === null || v === undefined ? '' : v ).trim().toLowerCase();

/** YAML's yes, as a person writes it on a page: true, "true", "yes". */
function said( v ) {
	return v === true || /^(true|yes|on|1)$/.test( lower( v ) );
}

/**
 * What a Release is, to someone looking for something to play.
 *
 * file_type is the type of what was uploaded ('video/mov'), not of what is
 * pinned, and older pages have no release_type at all, so both are asked.
 *
 * @param {Object} data The page's YAML.
 * @return {string} video, record, track, audio, image or other.
 */
export function kindOf( data ) {
	const type = lower( data.release_type );
	const file = lower( data.file_type );
	if ( type === 'record' || Array.isArray( data.tracks ) ) {
		return 'record';
	}
	if ( type === 'track' || data.parent_release ) {
		return 'track';
	}
	if ( type === 'video' || type === 'blue-railroad' || file === 'video' || file.startsWith( 'video/' ) ) {
		return 'video';
	}
	if ( file.startsWith( 'audio/' ) ) {
		return 'audio';
	}
	if ( file.startsWith( 'image/' ) ) {
		return 'image';
	}
	return 'other';
}

function isoTime( v ) {
	if ( v instanceof Date ) {
		return isNaN( v ) ? null : v.toISOString();
	}
	const t = Date.parse( String( v || '' ) );
	return isNaN( t ) ? null : new Date( t ).toISOString();
}

function names( v ) {
	const list = Array.isArray( v ) ? v : ( v ? String( v ).split( /\s*[,;]\s*/ ) : [] );
	return list.map( ( n ) => String( n === null || n === undefined ? '' : n ).trim() ).filter( Boolean );
}

function wholeNumber( v ) {
	const n = Number( v );
	return Number.isFinite( n ) && n > 0 ? Math.round( n ) : null;
}

/** A page's address on the wiki. */
export function wikiPage( title ) {
	return WIKI + '/wiki/' + encodeURIComponent( String( title ).replace( / /g, '_' ) )
		.replace( /%3A/g, ':' ).replace( /%2F/g, '/' );
}

/** A file uploaded to the wiki, at a width: Special:FilePath answers with the picture itself. */
export function wikiFile( name, width = 640 ) {
	return WIKI + '/wiki/Special:FilePath/' + encodeURIComponent( String( name ).replace( / /g, '_' ) ) + '?width=' + width;
}

/** Something under a CID on the gateway. */
export function pinned( cid, path = '' ) {
	return GATEWAY + '/ipfs/' + normalCid( cid ) + ( path ? '/' + path : '' );
}

/**
 * One Release page as the front end shows it.
 *
 * @param {Object} page {title, pageid, data: the page's YAML, created: when the page was made (ISO) or null}
 * @return {?Object} Null for a page that isn't a release, or one marked for deletion.
 */
export function itemFrom( page ) {
	const named = releaseTitle( page.title );
	const data = page.data;
	if ( ! named || named.sub || ! data || typeof data !== 'object' || Array.isArray( data ) ) {
		return null;
	}
	// A dupe on its way out (delete: true, with a removal_reason), or unpinned: nothing to show.
	if ( said( data.delete ) || said( data.unpin ) ) {
		return null;
	}
	const kind = kindOf( data );
	const transcode = data.transcode && typeof data.transcode === 'object' ? data.transcode : null;
	const source = ( transcode && transcode.source ) || {};
	const cid = named.cid;
	const item = {
		cid,
		page: 'Release:' + String( page.title ).slice( 'Release:'.length ),
		kind,
		type: lower( data.release_type ) || null,
		fileType: lower( data.file_type ) || null,
		title: String( data.title === null || data.title === undefined ? '' : data.title ).trim() || cid,
		description: String( data.description || '' ).trim(),
		by: String( data.uploaded_by || '' ).replace( /^wiki:/, '' ).trim() || null,
		// When it was sent, where the page says; else when its page was made, which is seconds later.
		at: isoTime( data.created_at ) || isoTime( page.created ),
		block: wholeNumber( data.upload_blockheight ) || wholeNumber( data.blockheight ),
		size: wholeNumber( data.file_size ),
		performers: names( data.performers || data.participants ),
		venue: String( data.venue || '' ).trim() || null,
		warning: String( data.content_warning || '' ).trim() || null,
		duration: Number( source.duration_seconds ) > 0 ? Number( source.duration_seconds ) : ( Number( data.duration ) > 0 ? Number( data.duration ) : null ),
		infohash: lower( data.bittorrent_infohash ) || null,
		torrent: String( data.bittorrent_torrent_url || '' ).trim() || null,
		trackers: names( data.bittorrent_trackers ),
		captions: false,
		charted: false,
		ensemble: [],
	};
	if ( kind === 'video' ) {
		// What delivery-kid encodes is an HLS folder under the CID, whatever file_type says of the upload.
		item.hls = !! transcode || item.fileType === 'video/hls';
		item.upright = Number( transcode && transcode.output_height ) > Number( transcode && transcode.output_width );
		// A still pinned beside the stream, or (Blue Railroad) a picture on the wiki. Older pins have neither,
		// and nothing says which: the page tries poster.jpg and shows a plain tile where there is none.
		item.poster = data.thumbnail ? wikiFile( data.thumbnail ) : pinned( cid, 'poster.jpg' );
	}
	if ( kind === 'image' ) {
		item.poster = pinned( cid );
	}
	if ( kind === 'record' ) {
		item.tracks = ( Array.isArray( data.tracks ) ? data.tracks : [] )
			.filter( ( t ) => t && t.cid )
			.map( ( t, i ) => ( {
				cid: normalCid( t.cid ),
				title: String( t.title === null || t.title === undefined ? '' : t.title ).trim() || normalCid( t.cid ),
				n: wholeNumber( t.track_number ) || i + 1,
			} ) )
			.sort( ( a, b ) => a.n - b.n );
	}
	if ( kind === 'track' ) {
		item.parent = data.parent_release ? normalCid( data.parent_release ) : null;
		item.n = wholeNumber( data.track_number );
	}
	if ( kind === 'track' || kind === 'audio' ) {
		const encodings = data.encodings && typeof data.encodings === 'object' ? data.encodings : null;
		item.encodings = encodings ? Object.fromEntries(
			Object.entries( encodings ).filter( ( [ , v ] ) => v ).map( ( [ k, v ] ) => [ lower( k ), normalCid( v ) ] )
		) : null;
	}
	return item;
}

/**
 * The catalog, from every page in the Release namespace.
 *
 * @param {Array<{title: string, pageid: number, data: ?Object}>} pages Each page with its YAML; a subpage's data is not read.
 * @param {Object<number, string>} created When each page was made, by page id: a moved page keeps its id.
 * @return {{items: Object[], byCid: Object<string, Object>}} Newest first.
 */
export function buildCatalog( pages, created = {} ) {
	const byCid = {};
	const subs = [];
	for ( const page of pages || [] ) {
		const named = releaseTitle( page.title );
		if ( ! named ) {
			continue;
		}
		if ( named.sub ) {
			subs.push( { ...named, data: page.data } );
			continue;
		}
		const item = itemFrom( { ...page, created: created[ page.pageid ] || null } );
		if ( item ) {
			byCid[ item.cid ] = item;
		}
	}
	for ( const { cid, sub, data } of subs ) {
		const item = byCid[ cid ];
		if ( ! item ) {
			continue;
		}
		if ( lower( sub ) === 'captions' ) {
			item.captions = true;
		}
		if ( sub === 'Metadata' ) {
			// A chart in Rabbithole's editor: the song has been worked on there.
			item.charted = true;
			// and who plays on it, where the chart says: the names its ensemble is keyed by
			const ens = data && typeof data === 'object' && ! Array.isArray( data ) ? data.ensemble : null;
			if ( ens && typeof ens === 'object' && ! Array.isArray( ens ) ) {
				item.ensemble = Object.keys( ens ).map( ( n ) => n.trim() ).filter( Boolean );
			}
		}
	}
	// A track says its record; a record says its tracks. Each is filled in from the other, so a record's
	// page lists what the wiki has for each of its songs, and a song knows the record it is on.
	for ( const item of Object.values( byCid ) ) {
		if ( item.kind !== 'record' ) {
			continue;
		}
		for ( const track of item.tracks ) {
			const own = byCid[ track.cid ];
			if ( own && own.kind === 'track' && ! own.parent ) {
				own.parent = item.cid;
			}
		}
		const orphans = Object.values( byCid ).filter( ( t ) => t.kind === 'track' && t.parent === item.cid
			&& ! item.tracks.some( ( listed ) => listed.cid === t.cid ) );
		for ( const t of orphans ) {
			item.tracks.push( { cid: t.cid, title: t.title, n: t.n || item.tracks.length + 1 } );
		}
		item.tracks.sort( ( a, b ) => a.n - b.n );
	}
	return { items: newestFirst( Object.values( byCid ) ), byCid };
}

/** Newest first: by when it was sent, then by block, then by name, so the order never shuffles between loads. */
export function newestFirst( items ) {
	return items.slice().sort( ( a, b ) =>
		( Date.parse( b.at || '' ) || 0 ) - ( Date.parse( a.at || '' ) || 0 )
		|| ( b.block || 0 ) - ( a.block || 0 )
		|| a.title.localeCompare( b.title ) || a.cid.localeCompare( b.cid ) );
}

/**
 * The shelves along the top. A song on a record isn't on the front shelf:
 * its record is, and twelve tiles for one album would bury a week of videos.
 */
export const SHELVES = [
	{ key: 'all', label: 'Everything', has: ( i ) => i.kind !== 'track' },
	{ key: 'video', label: 'Videos', has: ( i ) => i.kind === 'video' },
	{ key: 'record', label: 'Records', has: ( i ) => i.kind === 'record' },
	{ key: 'song', label: 'Songs', has: ( i ) => i.kind === 'track' || i.kind === 'audio' },
	{ key: 'blue-railroad', label: 'Blue Railroad', has: ( i ) => i.type === 'blue-railroad' },
	{ key: 'other', label: 'Other', has: ( i ) => i.kind === 'image' || i.kind === 'other' },
];

export function shelf( key ) {
	return SHELVES.find( ( s ) => s.key === key ) || SHELVES[ 0 ];
}

/** Every word of a search is somewhere in what the release says of itself. A search looks at songs too. */
export function matches( item, words ) {
	if ( ! words.length ) {
		return true;
	}
	const hay = [ item.title, item.description, item.by, item.venue, item.cid, item.type, ...item.performers,
		...( item.tracks || [] ).map( ( t ) => t.title ) ].filter( Boolean ).join( '\n' ).toLowerCase();
	return words.every( ( w ) => hay.includes( w ) );
}

/**
 * What a shelf shows, for a search or none.
 *
 * @param {Object[]} items The catalog, newest first.
 * @param {{shelf?: string, q?: string}} asked
 * @return {Object[]}
 */
export function shown( items, { shelf: key = 'all', q = '' } = {} ) {
	const words = lower( q ).split( /\s+/ ).filter( Boolean );
	const on = shelf( key );
	// Searching everything finds songs too: someone typing a song's name wants the song.
	const has = on.key === 'all' && words.length ? () => true : on.has;
	return items.filter( ( i ) => has( i ) && matches( i, words ) );
}

/** 78.5 -> "1:18"; 3725 -> "1:02:05". */
export function clock( seconds ) {
	if ( ! ( Number( seconds ) > 0 ) ) {
		return '';
	}
	const s = Math.round( Number( seconds ) );
	const h = Math.floor( s / 3600 );
	const m = Math.floor( ( s % 3600 ) / 60 );
	const two = ( n ) => String( n ).padStart( 2, '0' );
	return h ? `${ h }:${ two( m ) }:${ two( s % 60 ) }` : `${ m }:${ two( s % 60 ) }`;
}

/** How long ago, in the one unit that says it: "3 days ago". Empty when nobody knows. */
export function ago( iso, now = Date.now() ) {
	const t = Date.parse( iso || '' );
	if ( isNaN( t ) ) {
		return '';
	}
	const s = Math.max( 0, ( now - t ) / 1000 );
	const steps = [ [ 60, 'second' ], [ 60, 'minute' ], [ 24, 'hour' ], [ 7, 'day' ], [ 4.348, 'week' ], [ 12, 'month' ], [ Infinity, 'year' ] ];
	let n = s;
	for ( const [ per, unit ] of steps ) {
		if ( n < per ) {
			if ( unit === 'second' ) {
				return 'just now';
			}
			const whole = Math.floor( n );
			return `${ whole } ${ unit }${ whole === 1 ? '' : 's' } ago`;
		}
		n /= per;
	}
	return '';
}

/** 192633666 -> "184 MB". */
export function bytes( n ) {
	if ( ! ( n > 0 ) ) {
		return '';
	}
	const units = [ 'B', 'KB', 'MB', 'GB', 'TB' ];
	let i = 0;
	while ( n >= 1024 && i < units.length - 1 ) {
		n /= 1024;
		i++;
	}
	return ( n >= 100 || i === 0 ? Math.round( n ) : n.toFixed( 1 ) ) + ' ' + units[ i ];
}

/** 26587204 -> "26,587,204", whatever the reader's locale: a block height is read the same everywhere. */
export function blockLabel( n ) {
	return String( n ).replace( /\B(?=(\d{3})+(?!\d))/g, ',' );
}

/** A magnet link for a release that has a torrent. */
export function magnet( item ) {
	if ( ! item.infohash ) {
		return null;
	}
	const parts = [ 'xt=urn:btih:' + item.infohash, 'dn=' + encodeURIComponent( item.title ) ];
	for ( const tracker of item.trackers || [] ) {
		parts.push( 'tr=' + encodeURIComponent( tracker ) );
	}
	return 'magnet:?' + parts.join( '&' );
}

/**
 * Can Rabbithole play it? Rabbithole is a record player: it plays a song
 * that has encodings (a record's track) or is an audio file by itself
 * (rabbithole src/wiki/api.js, loadTrack). A video has no sound file of its
 * own, only a stream, so it stays here.
 */
export function playsInRabbithole( item ) {
	return !! item && ( item.kind === 'track' || item.kind === 'audio' );
}

/** The songs a release puts in a Rabbithole playlist: itself, or (a record) each of its tracks, in order. */
export function songsOf( item, byCid = {} ) {
	if ( ! item ) {
		return [];
	}
	if ( item.kind === 'record' ) {
		return item.tracks.map( ( t ) => ( { cid: t.cid, title: ( byCid[ t.cid ] || t ).title } ) );
	}
	return playsInRabbithole( item ) ? [ { cid: item.cid, title: item.title } ] : [];
}

/**
 * Rabbithole's address for a list of songs, played in that order.
 *
 * `tracks` is the whole list, parted by | (the one mark a wiki title can't
 * hold, so a song named by its readable alias can be on a list too; rabbithole
 * src/playlist-order.js); `track` is the song it starts on. A Rabbithole
 * that doesn't know `tracks` yet still plays the first song, where one that
 * named only the list would open on its own default and play nothing asked
 * for. One song needs no list; a record is asked for by its own name, so
 * Rabbithole hands out its running order as it does anywhere else.
 *
 * @param {string[]} cids
 * @return {?string}
 */
export function rabbitholeLink( cids ) {
	const list = ( cids || [] ).map( normalCid ).filter( Boolean );
	if ( ! list.length ) {
		return null;
	}
	const params = new URLSearchParams( { track: list[ 0 ] } );
	if ( list.length > 1 ) {
		params.set( 'tracks', list.join( '|' ) );
	}
	params.set( 'play', '1' );
	return RABBITHOLE + '?' + params.toString();
}

/**
 * The bacon graph of a release that has an ensemble: who is in it, and how
 * each is tied to everyone else (Justin, #general, 15 Dec 2026: "For
 * Releases where we have an ensemble, can we show a bacon graph?").
 *
 * The graph holds a video with two or more performers as a night of its own,
 * `video:<cid>`; a song whose chart names its ensemble either as a record of
 * its own, `release:<cid>`, or, where a Song page has it as a cut, by its
 * CID. The graph reads `m` first and `cut` after, so a song's link names
 * both and opens whichever the graph has. One person ties nobody to anybody:
 * no graph for one.
 *
 * @param {Object} item
 * @return {?string}
 */
export function baconLink( item ) {
	const cid = normalCid( item.cid );
	if ( item.kind === 'video' && ( item.performers || [] ).length >= 2 ) {
		return BACON + '?' + new URLSearchParams( { m: 'video:' + cid } ).toString();
	}
	if ( item.kind !== 'video' && ( item.ensemble || [] ).length >= 2 ) {
		return BACON + '?' + new URLSearchParams( { m: 'release:' + cid, cut: cid } ).toString();
	}
	return null;
}

/** Rabbithole's address for a whole record. */
export function rabbitholeRecord( cid ) {
	return RABBITHOLE + '?' + new URLSearchParams( { record: normalCid( cid ), play: '1' } ).toString();
}

/**
 * Which encoding of a song this browser can play: ogg where it can (a
 * quarter the size), else flac. As Rabbithole chooses (its pickEncoding).
 *
 * @param {?Object} encodings {ogg: cid, flac: cid}
 * @param {Function} canPlay (mime) => boolean
 * @return {?string} The CID to play.
 */
export function pickEncoding( encodings, canPlay ) {
	if ( ! encodings ) {
		return null;
	}
	if ( encodings.ogg && canPlay( 'audio/ogg; codecs="vorbis"' ) ) {
		return encodings.ogg;
	}
	if ( encodings.flac && canPlay( 'audio/flac' ) ) {
		return encodings.flac;
	}
	return encodings.ogg || encodings.flac || Object.values( encodings )[ 0 ] || null;
}

/**
 * The audio file in an upload's folder, as "<cid>/<name>", from the
 * gateway's listing of it; null if it lists none. A song sent on its own is
 * pinned as a folder holding the file and a metadata.json.
 */
export function audioInFolder( html, cid ) {
	const prefix = '/ipfs/' + cid + '/';
	for ( const [ , href ] of String( html ).matchAll( /href="([^"]+)"/g ) ) {
		const path = href.split( '?' )[ 0 ];
		if ( path.startsWith( prefix ) && /\.(mp3|ogg|oga|flac|wav|m4a|aac|opus)$/i.test( path ) ) {
			return path.slice( '/ipfs/'.length );
		}
	}
	return null;
}

/**
 * The playlist someone is putting together for Rabbithole, as kept in the
 * browser. Each of these returns a new list; none changes the one given.
 */
export const playlist = {
	add( list, songs ) {
		const have = new Set( list.map( ( s ) => s.cid ) );
		return list.concat( songs.filter( ( s ) => s && s.cid && ! have.has( s.cid ) && have.add( s.cid ) ) );
	},
	remove( list, cid ) {
		return list.filter( ( s ) => s.cid !== cid );
	},
	move( list, cid, by ) {
		const at = list.findIndex( ( s ) => s.cid === cid );
		const to = at + by;
		if ( at < 0 || to < 0 || to >= list.length ) {
			return list;
		}
		const next = list.slice();
		next.splice( to, 0, next.splice( at, 1 )[ 0 ] );
		return next;
	},
	has( list, cid ) {
		return list.some( ( s ) => s.cid === cid );
	},
	/** What was kept, read back: only songs with a CID and a name, however the stored text came out. */
	read( text ) {
		try {
			const list = JSON.parse( text || '[]' );
			return Array.isArray( list )
				? list.filter( ( s ) => s && typeof s.cid === 'string' && s.cid ).map( ( s ) => ( { cid: s.cid, title: String( s.title || s.cid ) } ) )
				: [];
		} catch ( err ) {
			return [];
		}
	},
};

/** The front end's own address for a release, a shelf or a search. */
export function address( { v = null, shelf: key = 'all', q = '' } = {} ) {
	const params = new URLSearchParams();
	if ( v ) {
		params.set( 'v', v );
	} else {
		if ( key && key !== 'all' ) {
			params.set( 'shelf', key );
		}
		if ( q ) {
			params.set( 'q', q );
		}
	}
	const query = params.toString();
	return '/' + ( query ? '?' + query : '' );
}

/** What an address asks for. */
export function asked( search ) {
	const params = new URLSearchParams( search || '' );
	const v = params.get( 'v' );
	return {
		v: v ? normalCid( v ) : null,
		shelf: shelf( params.get( 'shelf' ) ).key,
		q: params.get( 'q' ) || '',
		// A moment in it, as PickiPedia's player takes: ?t=14:32 or ?t=872.
		t: timecode( params.get( 't' ) ),
	};
}

/** "14:32", "1:02:03" or "872", in seconds; 0 for anything else. */
export function timecode( raw ) {
	if ( ! raw ) {
		return 0;
	}
	const parts = String( raw ).trim().split( ':' );
	if ( parts.some( ( p ) => p === '' || isNaN( Number( p ) ) ) ) {
		return 0;
	}
	return parts.reduce( ( acc, p ) => acc * 60 + Number( p ), 0 );
}
