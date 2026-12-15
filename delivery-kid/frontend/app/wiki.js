/**
 * What the front end asks of PickiPedia and of the gateway.
 *
 * The wiki's API answers anyone from anywhere when asked with origin=*, so
 * this page needs no server of its own behind it: delivery-kid's pinning
 * service can be down, or mid-deploy, and the feed still loads. Four
 * requests make the catalog today (three of fifty pages each, and the
 * creation log). When there are thousands of releases that stops being
 * reasonable, and the answer is one list from one place; until then,
 * nothing is kept twice.
 */

import { GATEWAY, RELEASE_NS, WIKI } from './config.js';
import { audioInFolder, buildCatalog, normalCid, pinned } from './catalog.js';

/* global jsyaml */

export async function api( params, { signal } = {} ) {
	const url = WIKI + '/api.php?' + new URLSearchParams( { format: 'json', formatversion: '2', origin: '*', ...params } );
	const response = await fetch( url, { signal } );
	if ( ! response.ok ) {
		throw new Error( 'PickiPedia answered ' + response.status );
	}
	const answer = await response.json();
	if ( answer.error ) {
		throw new Error( answer.error.info || answer.error.code || 'PickiPedia refused the question' );
	}
	return answer;
}

/** Ask until the wiki has no more to say; `take` is given each answer. */
async function all( params, take, { signal } = {} ) {
	let more = {};
	for ( let asked = 0; asked < 400; asked++ ) {
		const answer = await api( { ...params, ...more }, { signal } );
		take( answer );
		if ( ! answer.continue ) {
			return;
		}
		more = answer.continue;
	}
}

/** Every page in the Release namespace: {title, pageid, model, text}. */
export async function releasePages( { signal } = {} ) {
	const pages = {};
	await all( {
		action: 'query', generator: 'allpages', gapnamespace: RELEASE_NS, gaplimit: 'max', gapfilterredir: 'nonredirects',
		prop: 'revisions', rvprop: 'content', rvslots: 'main',
	}, ( answer ) => {
		for ( const p of ( answer.query && answer.query.pages ) || [] ) {
			const page = pages[ p.pageid ] || ( pages[ p.pageid ] = { title: p.title, pageid: p.pageid, model: null, text: null } );
			const slot = p.revisions && p.revisions[ 0 ] && p.revisions[ 0 ].slots && p.revisions[ 0 ].slots.main;
			if ( slot ) {
				page.model = slot.contentmodel;
				page.text = slot.content;
			}
		}
	}, { signal } );
	return Object.values( pages );
}

/** When each page in the namespace was made, by page id: a page moved to another title keeps its id. */
export async function createdTimes( { signal } = {} ) {
	const created = {};
	await all( {
		action: 'query', list: 'logevents', letype: 'create', lenamespace: RELEASE_NS, leprop: 'ids|timestamp', lelimit: 'max',
	}, ( answer ) => {
		for ( const e of ( answer.query && answer.query.logevents ) || [] ) {
			if ( e.pageid && ! created[ e.pageid ] ) {
				created[ e.pageid ] = e.timestamp;
			}
		}
	}, { signal } );
	return created;
}

/** A Release page's YAML, or null where it doesn't parse: one bad page costs one tile, not the feed. */
export function yamlOf( text ) {
	try {
		// JSON_SCHEMA: a title of digits and dashes stays the text a person wrote, never a date.
		const data = jsyaml.load( String( text || '' ), { schema: jsyaml.JSON_SCHEMA } );
		return data && typeof data === 'object' ? data : null;
	} catch ( err ) {
		return null;
	}
}

/** The catalog, fresh from the wiki. */
export async function loadCatalog( { signal } = {} ) {
	const [ pages, created ] = await Promise.all( [
		releasePages( { signal } ),
		// Without the log, a release with no created_at of its own sorts last; the feed still stands.
		createdTimes( { signal } ).catch( () => ( {} ) ),
	] );
	return buildCatalog( pages.map( ( p ) => ( {
		title: p.title, pageid: p.pageid, data: p.model === 'release-yaml' || p.model === 'recording-metadata-yaml' ? yamlOf( p.text ) : null,
	} ) ), created );
}

const KEPT = 'dk-catalog-v1';

/** The catalog as it was last time, so the page has something to show before the wiki answers. */
export function keptCatalog() {
	try {
		const kept = JSON.parse( window.localStorage.getItem( KEPT ) || 'null' );
		if ( kept && Array.isArray( kept.items ) ) {
			return { items: kept.items, byCid: Object.fromEntries( kept.items.map( ( i ) => [ i.cid, i ] ) ), at: kept.at };
		}
	} catch ( err ) {
		// Private windows, a full store, an old shape: start empty.
	}
	return null;
}

export function keepCatalog( catalog ) {
	try {
		window.localStorage.setItem( KEPT, JSON.stringify( { at: Date.now(), items: catalog.items } ) );
	} catch ( err ) {
		// Nothing to do: the next visit asks the wiki first, as this one did.
	}
}

/**
 * Captions for a release, as WebVTT, or '' where it has none. They live on
 * the wiki (Release:<cid>/captions, WebVTT or SRT), not in the pin: a CID
 * can't change, and captions get corrected long after.
 */
export async function captionsOf( item, { signal } = {} ) {
	try {
		const answer = await api( { action: 'query', prop: 'revisions', rvprop: 'content', rvslots: 'main', titles: item.page + '/captions' }, { signal } );
		const page = answer.query && answer.query.pages && answer.query.pages[ 0 ];
		const text = page && page.revisions && page.revisions[ 0 ].slots.main.content;
		return toWebVtt( text );
	} catch ( err ) {
		return '';
	}
}

/** WebVTT as written, or SRT turned into it; '' if there are no cues. As PickiPedia's own player does. */
export function toWebVtt( text ) {
	text = String( text || '' ).replace( /^﻿/, '' ).replace( /\r\n?/g, '\n' ).trim();
	if ( ! /-->/.test( text ) ) {
		return '';
	}
	if ( /^WEBVTT/.test( text ) ) {
		return text + '\n';
	}
	return 'WEBVTT\n\n' + text.replace( /(\d{1,2}:\d{2}:\d{2}),(\d{3})/g, '$1.$2' ) + '\n';
}

const covers = {};

/**
 * A record's own page on the wiki and its cover: {page, cover} (either may
 * be null). The release has no field for a cover, so it is found the long
 * way round, as Rabbithole finds it: the article that links the release
 * ([[4masks]]), and that article's first picture that isn't an instrument
 * icon. Asked once per record per visit.
 */
export function recordFace( cid ) {
	if ( ! covers[ cid ] ) {
		covers[ cid ] = ( async () => {
			const back = await api( { action: 'query', list: 'backlinks', bltitle: 'Release:' + cid, blnamespace: '0', bllimit: '5' } );
			const page = ( ( back.query && back.query.backlinks ) || [] ).map( ( b ) => b.title )[ 0 ] || null;
			if ( ! page ) {
				return { page: null, cover: null };
			}
			const pictures = await api( { action: 'query', titles: page, prop: 'images', imlimit: '50' } );
			const first = ( ( pictures.query.pages[ 0 ] || {} ).images || [] ).map( ( i ) => i.title )
				.filter( ( t ) => ! /Instrument-icon-/i.test( t ) )[ 0 ];
			if ( ! first ) {
				return { page, cover: null };
			}
			const info = await api( { action: 'query', titles: first, prop: 'imageinfo', iiprop: 'url', iiurlwidth: '480' } );
			const ii = ( ( info.query.pages[ 0 ] || {} ).imageinfo || [] )[ 0 ];
			return { page, cover: ( ii && ( ii.thumburl || ii.url ) ) || null };
		} )().catch( () => ( { page: null, cover: null } ) );
	}
	return covers[ cid ];
}

/**
 * Where a song sent on its own can be played from: the CID itself where it
 * is the bare file, else the audio file in its folder. Null if neither.
 */
export async function loneAudio( cid, { signal } = {} ) {
	cid = normalCid( cid );
	const url = GATEWAY + '/ipfs/' + cid + '/';
	const head = await fetch( url, { method: 'HEAD', signal } );
	if ( /^audio\//.test( head.headers.get( 'content-type' ) || '' ) ) {
		return pinned( cid );
	}
	const listing = await fetch( url, { signal } );
	const path = listing.ok ? audioInFolder( await listing.text(), cid ) : null;
	return path ? GATEWAY + '/ipfs/' + path : null;
}
