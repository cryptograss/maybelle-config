/**
 * delivery-kid's front end: a feed of everything it distributes, a page to
 * play each thing on, and a playlist to hand to Rabbithole.
 *
 * Justin, #general, 11 Dec 2026: "a whole new front end for delivery-kid
 * that is sort of inspired by, like, YouTube ... a place where you can
 * easily see all the videos and the audio and everything that's recently
 * uploaded ... show things that are full records, show videos, and also be
 * able to use that interface to populate a rabbit hole playlist."
 *
 * One page, drawn from the catalog (catalog.js) and from where the address
 * says the reader is (?v=<cid>, ?shelf=, ?q=). What was here last visit is
 * shown at once; the wiki is asked meanwhile, and the page is drawn again
 * only if the answer differs, and never under someone who is watching.
 */

import {
	address, ago, asked, baconLink, blockLabel, bytes, clock, magnet, pickEncoding, pinned, playlist, playsInRabbithole,
	rabbitholeLink, rabbitholeRecord, SHELVES, shown, songsOf, wikiPage,
} from './catalog.js';
import { h, keep, kept } from './dom.js';
import { mountVideo } from './player.js';
import { keepCatalog, keptCatalog, loadCatalog, loneAudio, recordFace } from './wiki.js';

const LIST = 'dk-rabbithole-playlist';
const STALE_MS = 5 * 60 * 1000;

const state = {
	/** {items, byCid}: null until there is one, kept or fresh. */
	catalog: keptCatalog(),
	/** When the wiki last answered, this visit. */
	freshAt: 0,
	/** Why it didn't, the last time it was asked. */
	failed: null,
	at: asked( window.location.search ),
	/** The Rabbithole playlist being put together: [{cid, title}]. */
	list: playlist.read( kept( LIST, '[]' ) ),
	trayOpen: false,
};

const main = document.getElementById( 'main' );
const tray = document.getElementById( 'tray' );
const search = document.getElementById( 'search' );

/** The video on the page, if there is one, and the sound: both stop when the reader goes elsewhere. */
let player = null;
let sound = null;

// ---------------------------------------------------------------- small pieces

const nav = { nav: '' };
const out = { target: '_blank', rel: 'noopener' };

function day( iso ) {
	return new Date( iso ).toLocaleDateString( undefined, { day: 'numeric', month: 'short', year: 'numeric' } );
}

/** When, in full: what the short form's tooltip says, and what the page of a release prints. */
function whenInFull( item ) {
	const parts = [];
	if ( item.at ) {
		parts.push( new Date( item.at ).toLocaleString( undefined, { dateStyle: 'medium', timeStyle: 'short' } ) );
	}
	if ( item.block ) {
		parts.push( 'block ' + blockLabel( item.block ) );
	}
	return parts.join( ' · ' );
}

function dotted( parts ) {
	const kids = [];
	for ( const part of parts.filter( Boolean ) ) {
		if ( kids.length ) {
			kids.push( h( 'span', { class: 'dot', 'aria-hidden': 'true' }, ' · ' ) );
		}
		kids.push( part );
	}
	return kids;
}

/** A card's second line: who sent it and how long ago. */
function byline( item ) {
	return dotted( [
		item.by,
		item.at ? h( 'time', { dateTime: item.at, title: whenInFull( item ) }, ago( item.at ) ) : ( item.block ? 'block ' + blockLabel( item.block ) : null ),
	] );
}

/** A card's third line: who's on it and where, or the record a song is on. */
function people( item ) {
	const parts = [];
	if ( item.performers.length ) {
		const few = item.performers.slice( 0, 4 ).join( ', ' );
		parts.push( item.performers.length > 4 ? `${ few } +${ item.performers.length - 4 }` : few );
	}
	if ( item.venue ) {
		parts.push( item.venue );
	}
	const record = item.parent && state.catalog.byCid[ item.parent ];
	if ( record ) {
		parts.push( 'on ' + record.title );
	}
	return parts.length ? h( 'p', { class: 'line dim' }, dotted( parts ) ) : null;
}

/** A release's picture, or the plain tile it gets where it has none. */
function picture( item, { eager = false } = {} ) {
	const frame = h( 'span', { class: 'pic bare', dataset: { kind: item.kind } } );
	const show = ( src ) => {
		const img = h( 'img', { alt: '', loading: eager ? 'eager' : 'lazy', decoding: 'async', class: item.upright ? 'upright' : null } );
		img.addEventListener( 'load', () => frame.classList.remove( 'bare' ) );
		// No poster.jpg under an older pin, or a wiki that didn't answer: the tile stays plain.
		img.addEventListener( 'error', () => img.remove() );
		img.src = src;
		frame.append( img );
	};
	if ( item.warning ) {
		frame.append( h( 'span', { class: 'warned' }, '⚠ ', item.warning ) );
	} else if ( item.poster ) {
		show( item.poster );
	} else if ( item.kind === 'record' ) {
		recordFace( item.cid ).then( ( face ) => face.cover && show( face.cover ) );
	}
	return frame;
}

function badges( item ) {
	const marks = [];
	if ( item.kind === 'video' && item.duration ) {
		marks.push( h( 'span', { class: 'badge time' }, clock( item.duration ) ) );
	}
	if ( item.kind === 'record' && item.tracks.length ) {
		marks.push( h( 'span', { class: 'badge time' }, `${ item.tracks.length } song${ item.tracks.length === 1 ? '' : 's' }` ) );
	}
	const tags = [];
	if ( item.type === 'blue-railroad' ) {
		tags.push( 'Blue Railroad' );
	} else if ( item.kind === 'record' ) {
		tags.push( 'Record' );
	} else if ( item.kind === 'track' || item.kind === 'audio' ) {
		tags.push( 'Song' );
	}
	if ( item.captions ) {
		tags.push( 'CC' );
	}
	if ( tags.length ) {
		marks.push( h( 'span', { class: 'tags' }, tags.map( ( t ) => h( 'span', { class: 'badge' }, t ) ) ) );
	}
	return marks;
}

// ---------------------------------------------------------------- the playlist

function inList( item ) {
	const songs = songsOf( item, state.catalog ? state.catalog.byCid : {} );
	return songs.length > 0 && songs.every( ( s ) => playlist.has( state.list, s.cid ) );
}

function toggle( item ) {
	const songs = songsOf( item, state.catalog.byCid );
	state.list = inList( item )
		? songs.reduce( ( list, s ) => playlist.remove( list, s.cid ), state.list )
		: playlist.add( state.list, songs );
	listChanged();
}

function listChanged() {
	keep( LIST, JSON.stringify( state.list ) );
	renderTray();
	syncAdds();
}

/** The button that puts a release's songs in the playlist, or takes them out. Its words are syncAdds's. */
function addButton( item ) {
	return h( 'button', { type: 'button', class: 'add', dataset: { add: item.cid }, onclick: () => toggle( item ) } );
}

/** Every add button on the page says whether its songs are in the playlist now. */
function syncAdds() {
	if ( ! state.catalog ) {
		return;
	}
	for ( const button of document.querySelectorAll( 'button[data-add]' ) ) {
		const item = state.catalog.byCid[ button.dataset.add ] || { kind: 'track', cid: button.dataset.add, title: button.dataset.title || button.dataset.add };
		const n = songsOf( item, state.catalog.byCid ).length;
		const on = inList( item );
		button.setAttribute( 'aria-pressed', String( on ) );
		if ( item.kind === 'record' ) {
			button.textContent = on ? '✓ All in the playlist' : `＋ All ${ n } songs`;
			button.title = on ? 'Take this record’s songs out of your Rabbithole playlist' : 'Add this record’s songs to your Rabbithole playlist';
		} else {
			button.textContent = on ? '✓ In the playlist' : '＋ Rabbithole';
			button.title = on ? 'Take it out of your Rabbithole playlist' : 'Add it to your Rabbithole playlist';
		}
	}
}

function renderTray() {
	const n = state.list.length;
	tray.hidden = ! n;
	document.body.classList.toggle( 'has-tray', n > 0 );
	if ( ! n ) {
		state.trayOpen = false;
		tray.replaceChildren();
		return;
	}
	const link = rabbitholeLink( state.list.map( ( s ) => s.cid ) );
	const step = ( song, by, label, glyph ) => h( 'button', {
		type: 'button', 'aria-label': `${ label }: ${ song.title }`, title: label,
		disabled: playlist.move( state.list, song.cid, by ) === state.list,
		onclick: () => {
			state.list = playlist.move( state.list, song.cid, by );
			listChanged();
		},
	}, glyph );
	tray.classList.toggle( 'open', state.trayOpen );
	// h() leaves a null out; replaceChildren would print it. So the tray's two parts go through h().
	const parts = h( 'div', { class: 'trayparts' },
		h( 'div', { class: 'trayhead' },
			h( 'button', {
				type: 'button', class: 'traytoggle', 'aria-expanded': String( state.trayOpen ),
				onclick: () => {
					state.trayOpen = ! state.trayOpen;
					renderTray();
				},
			},
			h( 'span', { 'aria-hidden': 'true' }, '🐰 ' ),
			h( 'span', { class: 'traytitle' }, 'Rabbithole playlist' ),
			h( 'span', { class: 'traycount' }, `${ n } song${ n === 1 ? '' : 's' }` ),
			h( 'span', { class: 'chev', 'aria-hidden': 'true' }, state.trayOpen ? '▾' : '▴' ) ),
			h( 'a', { class: 'go', href: link, ...out }, '▶ Play in Rabbithole' ) ),
		state.trayOpen ? h( 'div', { class: 'traybody' },
			h( 'ol', null, state.list.map( ( song ) => h( 'li', null,
				h( 'span', { class: 't' }, song.title ),
				step( song, -1, 'Earlier', '↑' ),
				step( song, 1, 'Later', '↓' ),
				h( 'button', { type: 'button', 'aria-label': `Take out: ${ song.title }`, title: 'Take out', onclick: () => {
					state.list = playlist.remove( state.list, song.cid );
					listChanged();
				} }, '✕' ) ) ) ),
			h( 'p', { class: 'trayfoot' },
				copyButton( link, 'Copy the playlist’s link' ),
				h( 'button', { type: 'button', onclick: () => {
					state.list = [];
					listChanged();
				} }, 'Clear' ) ) ) : null );
	tray.replaceChildren( ...parts.childNodes );
}

/** A button that copies an address and says so, where it was pressed. */
function copyButton( text, label ) {
	const button = h( 'button', { type: 'button', onclick: async () => {
		try {
			await navigator.clipboard.writeText( text );
			button.textContent = 'Copied';
		} catch ( err ) {
			// No clipboard (an old browser, a page not in the foreground): show it to be copied by hand.
			window.prompt( 'Copy this address:', text );
		}
		setTimeout( () => {
			button.textContent = label;
		}, 1800 );
	} }, label );
	return button;
}

// ---------------------------------------------------------------- the feed

function card( item ) {
	const href = address( { v: item.cid } );
	return h( 'article', { class: 'card ' + item.kind },
		h( 'a', { class: 'thumb', href, dataset: nav, tabIndex: -1, 'aria-hidden': 'true' }, picture( item ), badges( item ) ),
		h( 'div', { class: 'meta' },
			h( 'h3', null, h( 'a', { href, dataset: nav }, item.title ) ),
			h( 'p', { class: 'line' }, byline( item ) ),
			people( item ),
			songsOf( item, state.catalog.byCid ).length ? addButton( item ) : null ) );
}

function notice() {
	if ( ! state.failed || ! state.catalog ) {
		return null;
	}
	const since = state.catalog.at ? ago( new Date( state.catalog.at ).toISOString() ) : '';
	return h( 'p', { class: 'notice', role: 'status' },
		`PickiPedia isn’t answering, so this is the catalog as it was ${ since || 'last time' }. `,
		h( 'button', { type: 'button', onclick: refresh }, 'Ask again' ) );
}

function feedView() {
	const { items } = state.catalog;
	const { q } = state.at;
	const list = shown( items, state.at );
	const chips = h( 'nav', { class: 'chips', 'aria-label': 'Shelves' }, SHELVES.map( ( s ) => h( 'a', {
		class: 'chip', href: address( { shelf: s.key, q } ), dataset: nav,
		'aria-current': s.key === state.at.shelf ? 'page' : null,
	}, s.label, h( 'span', { class: 'n' }, shown( items, { shelf: s.key, q } ).length ) ) ) );
	return h( 'div', { class: 'feed' },
		notice(),
		chips,
		q ? h( 'p', { class: 'found' }, `${ list.length } for “${ q }”` ) : null,
		list.length
			? h( 'div', { class: 'grid' }, list.map( card ) )
			: h( 'p', { class: 'empty' }, q ? 'Nothing here says that. Try fewer words, or another shelf.' : 'Nothing on this shelf yet.' ) );
}

function waitingView() {
	return h( 'div', { class: 'feed', 'aria-busy': 'true' },
		h( 'div', { class: 'grid' }, Array.from( { length: 8 }, () => h( 'div', { class: 'card ghost' }, h( 'span', { class: 'thumb' } ), h( 'span', { class: 'bar' } ), h( 'span', { class: 'bar short' } ) ) ) ) );
}

function failedView() {
	return h( 'div', { class: 'sorry', role: 'alert' },
		h( 'h1', null, 'The catalog didn’t arrive' ),
		h( 'p', null, 'What delivery-kid holds is listed on PickiPedia, and PickiPedia didn’t answer just now (', state.failed, '). The pins themselves are fine.' ),
		h( 'button', { type: 'button', class: 'primary', onclick: refresh }, 'Ask again' ) );
}

function missingView( cid ) {
	return h( 'div', { class: 'sorry' },
		h( 'h1', null, 'Nothing here by that name' ),
		h( 'p', null, 'No release on PickiPedia is called ', h( 'code', null, cid ), '. It may have been replaced by a newer pin, or the address may be cut short.' ),
		h( 'p', null,
			h( 'a', { class: 'button primary', href: '/', dataset: nav }, 'See everything' ), ' ',
			h( 'a', { class: 'button', href: wikiPage( 'Release:' + cid ), ...out }, 'Look on PickiPedia' ) ) );
}

// ---------------------------------------------------------------- one release

function headOf( item ) {
	return h( 'header', { class: 'head' },
		h( 'h1', null, item.title ),
		h( 'p', { class: 'facts' }, dotted( [
			item.by ? h( 'a', { href: wikiPage( 'User:' + item.by ), ...out }, item.by ) : null,
			item.at ? h( 'time', { dateTime: item.at, title: whenInFull( item ) }, day( item.at ) ) : null,
			item.block ? 'block ' + blockLabel( item.block ) : null,
			item.duration ? clock( item.duration ) : null,
			item.size ? bytes( item.size ) : null,
		] ) ) );
}

function actionsOf( item ) {
	const songs = songsOf( item, state.catalog.byCid );
	const bacon = baconLink( item );
	const listen = item.kind === 'record' ? ( songs.length ? rabbitholeRecord( item.cid ) : null )
		: ( playsInRabbithole( item ) ? rabbitholeLink( [ item.cid ] ) : null );
	return h( 'div', { class: 'actions' },
		listen ? h( 'a', { class: 'button carrot', href: listen, ...out }, '🐰 Listen in Rabbithole' ) : null,
		songs.length ? addButton( item ) : null,
		bacon ? h( 'a', { class: 'button', href: bacon, ...out, title: 'Who is in it, and how each is tied to everyone else: the Oracle of Bluegrass Bacon' }, '🥓 Bacon graph' ) : null,
		h( 'a', { class: 'button', href: wikiPage( item.page ), ...out, title: 'Its page on PickiPedia: credits, captions, discussion' }, 'Release page' ),
		item.torrent ? h( 'a', { class: 'button', href: item.torrent, title: 'The .torrent file' }, 'BitTorrent' ) : null,
		! item.torrent && magnet( item ) ? h( 'a', { class: 'button', href: magnet( item ) }, 'Magnet link' ) : null,
		h( 'a', { class: 'button', href: pinned( item.cid ), ...out, title: 'As pinned, on delivery-kid’s IPFS gateway' }, 'IPFS' ),
		copyButton( window.location.origin + address( { v: item.cid } ), 'Copy link' ) );
}

function aboutOf( item ) {
	const record = item.parent && state.catalog.byCid[ item.parent ];
	const rows = [];
	if ( item.warning ) {
		rows.push( h( 'p', { class: 'warning' }, '⚠ Content warning: ', item.warning ) );
	}
	if ( item.description ) {
		rows.push( h( 'p', { class: 'desc' }, item.description ) );
	}
	if ( item.performers.length ) {
		rows.push( h( 'p', { class: 'who' }, h( 'span', { class: 'label' }, 'With' ),
			item.performers.map( ( name ) => h( 'a', { class: 'person', href: wikiPage( name ), ...out }, name ) ) ) );
	}
	if ( item.venue ) {
		rows.push( h( 'p', { class: 'who' }, h( 'span', { class: 'label' }, 'At' ), h( 'a', { class: 'person', href: wikiPage( item.venue ), ...out }, item.venue ) ) );
	}
	if ( record ) {
		rows.push( h( 'p', { class: 'who' }, h( 'span', { class: 'label' }, 'On' ), h( 'a', { class: 'person', href: address( { v: record.cid } ), dataset: nav }, record.title ) ) );
	}
	if ( item.charted ) {
		rows.push( h( 'p', { class: 'who' }, h( 'span', { class: 'label' }, 'Charted' ), 'Who plays what, and when, is charted in Rabbithole.' ) );
	}
	rows.push( h( 'p', { class: 'cid' }, h( 'span', { class: 'label' }, 'CID' ), h( 'code', null, item.cid ) ) );
	return h( 'section', { class: 'about' }, rows );
}

/** Other videos, the ones with the same pickers or the same room first, then the newest. */
function moreOf( item ) {
	const near = ( other ) => other.performers.filter( ( p ) => item.performers.includes( p ) ).length * 2
		+ ( item.venue && other.venue === item.venue ? 1 : 0 );
	return state.catalog.items
		.filter( ( other ) => other.kind === 'video' && other.cid !== item.cid )
		.map( ( other, order ) => ( { other, order, near: near( other ) } ) )
		.sort( ( a, b ) => b.near - a.near || a.order - b.order )
		.slice( 0, 12 )
		.map( ( { other } ) => other );
}

function smallCard( item ) {
	const href = address( { v: item.cid } );
	return h( 'article', { class: 'card small ' + item.kind },
		h( 'a', { class: 'thumb', href, dataset: nav, tabIndex: -1, 'aria-hidden': 'true' }, picture( item ), badges( item ).slice( 0, 1 ) ),
		h( 'div', { class: 'meta' },
			h( 'h3', null, h( 'a', { href, dataset: nav }, item.title ) ),
			h( 'p', { class: 'line' }, byline( item ) ) ) );
}

function watchView( item ) {
	const stage = h( 'div', { class: 'stage' + ( item.upright ? ' upright' : '' ) } );
	const bar = h( 'div', { class: 'playbar' } );
	player = mountVideo( stage, bar, item, { start: state.at.t } );
	const more = moreOf( item );
	return h( 'div', { class: 'watch' },
		h( 'div', { class: 'primary' }, stage, bar, headOf( item ), actionsOf( item ), aboutOf( item ) ),
		more.length ? h( 'aside', { class: 'more' }, h( 'h2', null, 'More videos' ), more.map( smallCard ) ) : null );
}

/** Where a song plays from: the encoding this browser can play, or the file of a song sent on its own. */
async function soundOf( item ) {
	const probe = document.createElement( 'audio' );
	const encoded = pickEncoding( item.encodings, ( type ) => probe.canPlayType( type ) !== '' );
	return encoded ? pinned( encoded ) : loneAudio( item.cid ).catch( () => null );
}

function stopSound() {
	if ( sound ) {
		sound.pause();
		sound.removeAttribute( 'src' );
		sound = null;
	}
}

function recordView( item ) {
	const audio = h( 'audio', { controls: true, preload: 'none', hidden: true } );
	sound = audio;
	const now = h( 'p', { class: 'now', hidden: true, 'aria-live': 'polite' } );
	const cover = picture( item, { eager: true } );
	const page = h( 'a', { class: 'button', hidden: true, ...out } );
	recordFace( item.cid ).then( ( face ) => {
		if ( face.page ) {
			page.href = wikiPage( face.page );
			page.textContent = `“${ face.page }” on PickiPedia`;
			page.hidden = false;
		}
	} );
	const rows = [];
	async function play( index ) {
		const track = item.tracks[ index ];
		if ( ! track ) {
			return;
		}
		const own = state.catalog.byCid[ track.cid ] || { cid: track.cid, encodings: null };
		rows.forEach( ( row, i ) => row.classList.toggle( 'playing', i === index ) );
		now.hidden = false;
		now.textContent = 'Finding ' + track.title + '…';
		const src = await soundOf( own );
		if ( sound !== audio ) {
			return;   // the reader has gone elsewhere meanwhile
		}
		if ( ! src ) {
			now.textContent = 'No sound file this browser can play for ' + track.title + '.';
			return;
		}
		audio.hidden = false;
		audio.dataset.index = String( index );
		audio.src = src;
		now.textContent = `${ track.n }. ${ track.title }`;
		audio.play().catch( () => {} );
	}
	audio.addEventListener( 'ended', () => play( Number( audio.dataset.index ) + 1 ) );
	item.tracks.forEach( ( track, index ) => {
		const own = state.catalog.byCid[ track.cid ];
		rows.push( h( 'li', null,
			h( 'button', { type: 'button', class: 'play', 'aria-label': 'Play ' + track.title, onclick: () => play( index ) }, '▶' ),
			h( 'span', { class: 'n' }, track.n ),
			own ? h( 'a', { class: 't', href: address( { v: track.cid } ), dataset: nav }, track.title ) : h( 'span', { class: 't' }, track.title ),
			own && own.charted ? h( 'span', { class: 'badge', title: 'Charted in Rabbithole' }, '🐰' ) : null,
			h( 'button', { type: 'button', class: 'add', dataset: { add: track.cid, title: track.title }, onclick: () => toggle( own || { kind: 'track', cid: track.cid, title: track.title } ) } ) ) );
	} );
	return h( 'div', { class: 'record' },
		h( 'div', { class: 'recordhead' },
			h( 'div', { class: 'cover' }, cover ),
			h( 'div', null, headOf( item ), actionsOf( item ), h( 'p', null, page ) ) ),
		h( 'div', { class: 'deck' }, now, audio ),
		item.tracks.length
			? h( 'ol', { class: 'tracks' }, rows )
			: h( 'p', { class: 'empty' }, 'This release lists no songs to play here. Its page on PickiPedia says what it holds.' ),
		aboutOf( item ) );
}

function songView( item ) {
	const audio = h( 'audio', { controls: true, preload: 'metadata' } );
	sound = audio;
	const now = h( 'p', { class: 'now', hidden: true } );
	soundOf( item ).then( ( src ) => {
		if ( sound !== audio ) {
			return;
		}
		if ( src ) {
			audio.src = src;
		} else {
			audio.hidden = true;
			now.hidden = false;
			now.textContent = 'No sound file this browser can play. The release’s own page has what was sent.';
		}
	} );
	const record = item.parent && state.catalog.byCid[ item.parent ];
	return h( 'div', { class: 'record song' },
		h( 'div', { class: 'recordhead' },
			h( 'div', { class: 'cover' }, record ? picture( record, { eager: true } ) : picture( item ) ),
			h( 'div', null, headOf( item ), h( 'div', { class: 'deck' }, audio, now ), actionsOf( item ) ) ),
		aboutOf( item ),
		record ? h( 'section', null,
			h( 'h2', null, 'On ', h( 'a', { href: address( { v: record.cid } ), dataset: nav }, record.title ) ),
			h( 'ol', { class: 'tracks plain' }, record.tracks.map( ( t ) => h( 'li', { class: t.cid === item.cid ? 'playing' : null },
				h( 'span', { class: 'n' }, t.n ),
				state.catalog.byCid[ t.cid ] ? h( 'a', { class: 't', href: address( { v: t.cid } ), dataset: nav }, t.title ) : h( 'span', { class: 't' }, t.title ) ) ) ) ) : null );
}

function plainView( item ) {
	// A picture pinned as the bare file shows; one pinned as a folder doesn't, and its links below still open it.
	const still = item.kind === 'image' ? h( 'div', { class: 'stage still' } ) : null;
	if ( still ) {
		still.append( h( 'img', { src: pinned( item.cid ), alt: item.title, onerror: () => still.remove() } ) );
	}
	return h( 'div', { class: 'watch' },
		h( 'div', { class: 'primary' }, still, headOf( item ), actionsOf( item ), aboutOf( item ) ) );
}

function releaseView( item ) {
	if ( item.kind === 'video' ) {
		return watchView( item );
	}
	if ( item.kind === 'record' ) {
		return recordView( item );
	}
	return item.kind === 'track' || item.kind === 'audio' ? songView( item ) : plainView( item );
}

// ---------------------------------------------------------------- drawing, and going places

function renderMain() {
	if ( player ) {
		player.destroy();
		player = null;
	}
	stopSound();
	const { v, q } = state.at;
	document.body.classList.toggle( 'watching', !! v );
	let title = '';
	if ( ! state.catalog ) {
		main.replaceChildren( state.failed ? failedView() : waitingView() );
	} else if ( v ) {
		const item = state.catalog.byCid[ v ];
		// Before the wiki has answered this visit, a name the kept catalog doesn't know may just be new.
		main.replaceChildren( item ? releaseView( item ) : ( state.freshAt || state.failed ? missingView( v ) : waitingView() ) );
		title = item ? item.title : '';
	} else {
		main.replaceChildren( feedView() );
		title = q || ( state.at.shelf === 'all' ? '' : SHELVES.find( ( s ) => s.key === state.at.shelf ).label );
	}
	document.title = ( title ? title + ' · ' : '' ) + 'delivery-kid';
	syncAdds();
}

function arrive( { y = 0 } = {} ) {
	state.at = asked( window.location.search );
	if ( document.activeElement !== search ) {
		search.value = state.at.q;
	}
	renderMain();
	window.scrollTo( 0, y );
}

/** Go to one of this page's own addresses, keeping how far down the reader was for when they come back. */
function go( href, { replace = false } = {} ) {
	if ( ! replace ) {
		window.history.replaceState( { y: window.scrollY }, '' );
	}
	window.history[ replace ? 'replaceState' : 'pushState' ]( null, '', href );
	arrive();
	if ( ! replace ) {
		main.focus( { preventScroll: true } );
	}
}

async function refresh() {
	try {
		const fresh = await loadCatalog();
		const same = !! state.catalog && JSON.stringify( state.catalog.items ) === JSON.stringify( fresh.items );
		const knewIt = !! ( state.at.v && state.catalog && state.catalog.byCid[ state.at.v ] );
		const failedBefore = state.failed;
		// An address naming a release the kept catalog didn't know has been waiting on this answer to say
		// whether it is new or isn't there at all; it is owed one even when nothing else changed.
		const waiting = !! state.at.v && ! knewIt && ! state.freshAt;
		state.catalog = fresh;
		state.freshAt = Date.now();
		state.failed = null;
		keepCatalog( fresh );
		// Someone on a release's page keeps their player: what changed shows when they next go somewhere.
		if ( ( ! same || failedBefore || waiting ) && ! knewIt ) {
			renderMain();
		}
		renderTray();
	} catch ( err ) {
		state.failed = ( err && err.message ) || String( err );
		if ( ! ( state.at.v && state.catalog && state.catalog.byCid[ state.at.v ] ) ) {
			renderMain();
		}
	}
}

document.addEventListener( 'click', ( event ) => {
	const link = event.target.closest ? event.target.closest( 'a[data-nav]' ) : null;
	if ( ! link || event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey ) {
		return;
	}
	event.preventDefault();
	go( link.getAttribute( 'href' ) );
} );

window.history.scrollRestoration = 'manual';
window.addEventListener( 'popstate', ( event ) => arrive( { y: ( event.state && event.state.y ) || 0 } ) );

let typing = null;
search.addEventListener( 'input', () => {
	clearTimeout( typing );
	typing = setTimeout( () => {
		const q = search.value.trim();
		if ( q === state.at.q && ! state.at.v ) {
			return;
		}
		// From a release's page a search goes to the feed, which is where what it finds is. One step of
		// history for a whole search, however many letters it took.
		go( address( { shelf: state.at.v ? 'all' : state.at.shelf, q } ), { replace: ! state.at.v } );
	}, 160 );
} );
document.getElementById( 'find' ).addEventListener( 'submit', ( event ) => {
	event.preventDefault();
	search.blur();   // on a phone, the keyboard goes and the results are seen
} );
document.addEventListener( 'keydown', ( event ) => {
	const field = /^(input|textarea|select)$/i.test( event.target.tagName ) || event.target.isContentEditable;
	if ( event.key === '/' && ! field && ! event.metaKey && ! event.ctrlKey && ! event.altKey ) {
		event.preventDefault();
		search.focus();
		search.select();
	}
} );

// A feed left open in a tab catches up when it is looked at again.
document.addEventListener( 'visibilitychange', () => {
	if ( document.visibilityState === 'visible' && Date.now() - state.freshAt > STALE_MS ) {
		refresh();
	}
} );

// Another tab of this page changed the playlist: this one says the same.
window.addEventListener( 'storage', ( event ) => {
	if ( event.key === LIST ) {
		state.list = playlist.read( event.newValue );
		renderTray();
		syncAdds();
	}
} );

search.value = state.at.q;
renderMain();
renderTray();
refresh();
