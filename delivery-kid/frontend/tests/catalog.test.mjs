/**
 * The catalog, made from Release pages as PickiPedia really holds them.
 *
 * release-pages.json is twelve pages of the Release namespace, fetched on
 * 11 Dec 2026 in the shape the front end's own request gets them: three
 * videos (one with pickers, one with a room, one upright), a record and two
 * of its songs, the chart of one of those, a Blue Railroad video whose CID
 * MediaWiki capitalised, a dupe marked for deletion, a song sent on its
 * own, and a record that lists nothing. So what is checked here is what
 * the feed does with the pages it will actually meet.
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { test } from 'node:test';

import {
	address, ago, asked, audioInFolder, baconLink, blockLabel, buildCatalog, bytes, clock, itemFrom, kindOf, magnet, normalCid,
	pickEncoding, playlist, playsInRabbithole, rabbitholeLink, rabbitholeRecord, releaseTitle, SHELVES, shown,
	songsOf, timecode, wikiFile, wikiPage,
} from '../app/catalog.js';
import { toWebVtt } from '../app/wiki.js';

const jsyaml = createRequire( import.meta.url )( '../vendor/js-yaml.min.js' );
const kept = JSON.parse( readFileSync( new URL( './release-pages.json', import.meta.url ), 'utf8' ) );

/** The fixture's pages as wiki.js hands them to buildCatalog: YAML parsed as it parses it. */
const pages = kept.pages.map( ( p ) => ( {
	title: p.title, pageid: p.pageid,
	data: p.model === 'release-yaml' ? jsyaml.load( p.text, { schema: jsyaml.JSON_SCHEMA } ) : null,
} ) );
const catalog = buildCatalog( pages, kept.created );
const { byCid } = catalog;

const JAM = 'QmUdQW5KDBQ1wezXRXMRWukWosxi9wDD5zWyQTQ7CEfPwZ';       // Amazing little jam at Dee's
const RYMAN = 'Qmcjucfv92pWRKMYTdFQd219VHe6Gpkt7bQaHa5vzuYDYU';     // Allman Betts Family Revival
const UPRIGHT = 'QmPQbCpdWbjNuXXb11vCx8NKiNR4vwYvJVG3Rgfpkatpb1';   // a phone held upright
const RECORD = 'QmUWtV7fG1K9pM5TQSf5c38vmh9MtU6p3VNQuzaxvYr6ep';    // 4masks (RC1)
const SILVER = 'QmXJ8Ko7nx4SDrvRh3J5AZDjHf46UWbW3SaVymRhEhqHBv';    // Silver 44, charted
const PAINT = 'QmcBuh5HCvVCCdCz6KqWf891QkXeKc3T7QBaToYE8mSLtS';     // Paint Exchange
const SQUATS = 'bafybeiavz2kvaf4rfv7q46hxse4fk2tcqpzm4mgr67jbdqa2wpdarcie5y';
const DUPE = 'bafybeidyaqzk4o72h64p6fyhf5e4a3bowgclsyzzpd7ksbmqkqmkrfwccq';
const REUBENS = 'QmNogiUdf4xR98WZ3beGCUHJJ9RK9gkd91dsBKereUNVBd';   // sent on its own, an mp3
const ENCRYPTED = 'Qmc4KxbDdF7Z2SN3PM89Zd9ZZW56wZAneeTgvBAW2gtv9j'; // a record that lists nothing

test( 'a release is known by its CID as IPFS writes it', () => {
	assert.equal( normalCid( 'Bafybeiavz2kvaf4rfv7q46hxse4fk2tcqpzm4mgr67jbdqa2wpdarcie5y' ), SQUATS );
	assert.equal( normalCid( JAM ), JAM, 'a Qm… CID is case-sensitive and stays as it is' );
	assert.deepEqual( releaseTitle( 'Release:' + SILVER + '/Metadata' ), { cid: SILVER, sub: 'Metadata' } );
	assert.equal( releaseTitle( 'Cryptograss:Delivery-kid' ), null );
	// The page keeps the title the wiki gave it, so the link to it works.
	assert.equal( byCid[ SQUATS ].page, 'Release:Bafybeiavz2kvaf4rfv7q46hxse4fk2tcqpzm4mgr67jbdqa2wpdarcie5y' );
	assert.equal( wikiPage( byCid[ SQUATS ].page ), 'https://pickipedia.xyz/wiki/Release:Bafybeiavz2kvaf4rfv7q46hxse4fk2tcqpzm4mgr67jbdqa2wpdarcie5y' );
} );

test( 'each page is the kind of thing it is', () => {
	assert.equal( byCid[ JAM ].kind, 'video' );
	assert.equal( byCid[ RECORD ].kind, 'record' );
	assert.equal( byCid[ SILVER ].kind, 'track' );
	assert.equal( byCid[ SQUATS ].kind, 'video' );
	assert.equal( byCid[ SQUATS ].type, 'blue-railroad' );
	assert.equal( byCid[ REUBENS ].kind, 'audio' );
	assert.equal( byCid[ ENCRYPTED ].kind, 'record' );
	// Older pages say only what was uploaded; pages with no type at all are 'other'.
	assert.equal( kindOf( { file_type: 'video/mp4' } ), 'video' );
	assert.equal( kindOf( { file_type: 'image/png', release_type: 'other' } ), 'image' );
	assert.equal( kindOf( { title: 'Unknown - MFS policy directory' } ), 'other' );
} );

test( 'a dupe on its way out, and a subpage, are not releases to show', () => {
	assert.equal( byCid[ DUPE ], undefined );
	assert.equal( catalog.items.length, 10, 'twelve pages: one deleted, one a chart' );
	assert.equal( itemFrom( { title: 'Release:' + JAM, data: { title: 'x', delete: 'yes' } } ), null );
	assert.equal( itemFrom( { title: 'Release:' + JAM, data: null } ), null, 'a page whose YAML did not parse' );
	assert.equal( itemFrom( { title: 'Release:' + JAM, data: [ 'a list' ] } ), null );
} );

test( 'a video says how long it is, who is in it, where, and what to show before it plays', () => {
	const jam = byCid[ JAM ];
	assert.equal( jam.title, 'Amazing little jam at Dee\'s for Lindsay\'s listening party' );
	assert.equal( jam.by, 'JMyles' );
	assert.deepEqual( jam.performers, [ 'Ruth Shumway', 'Lindsay Lou', 'Josh Rilko', 'Kyle Tuttle' ] );
	assert.equal( clock( jam.duration ), '1:19' );
	assert.equal( jam.block, 26587204, 'the block it was sent at, not the one it was played at' );
	assert.equal( jam.at, '2026-12-08T18:20:51.139Z' );
	assert.equal( jam.hls, true );
	assert.equal( jam.upright, false );
	assert.equal( jam.poster, 'https://ipfs.delivery-kid.pickipedia.xyz/ipfs/' + JAM + '/poster.jpg' );
	assert.equal( jam.torrent, 'https://delivery-kid.cryptograss.live/torrent/9888d93b0d7f476b28bbac6e4ee59b81c034b68f.torrent' );
	assert.equal( byCid[ RYMAN ].venue, 'The Ryman' );
	assert.equal( byCid[ UPRIGHT ].upright, true );
	// A Blue Railroad video's still is a picture on the wiki, and it was never encoded into a stream.
	assert.equal( byCid[ SQUATS ].poster, wikiFile( 'Blue_Railroad_Video_' + SQUATS + '.jpg' ) );
	assert.equal( byCid[ SQUATS ].hls, false );
} );

test( 'a page with no time of its own is dated by when its page was made', () => {
	assert.equal( byCid[ SQUATS ].at, '2026-03-04T15:12:48.000Z' );
	assert.equal( itemFrom( { title: 'Release:' + JAM, data: { title: 'x' }, created: null } ).at, null );
} );

test( 'the feed is newest first, and stays in that order', () => {
	const order = catalog.items.map( ( i ) => i.cid );
	assert.deepEqual( order.slice( 0, 3 ), [ JAM, RYMAN, UPRIGHT ] );
	assert.deepEqual( buildCatalog( pages.slice().reverse(), kept.created ).items.map( ( i ) => i.cid ), order );
} );

test( 'a record lists its songs in running order, and each song knows its record', () => {
	const record = byCid[ RECORD ];
	assert.equal( record.tracks.length, 11 );
	assert.deepEqual( record.tracks.slice( 0, 3 ).map( ( t ) => `${ t.n }. ${ t.title }` ), [ '1. Silver 44', '2. Paint Exchange', '3. Moon Factory' ] );
	assert.equal( byCid[ SILVER ].parent, RECORD );
	assert.deepEqual( Object.keys( byCid[ SILVER ].encodings ).sort(), [ 'flac', 'ogg' ] );
	assert.deepEqual( byCid[ ENCRYPTED ].tracks, [] );
} );

test( 'a chart or captions on the wiki show on the release', () => {
	assert.equal( byCid[ SILVER ].charted, true );
	assert.equal( byCid[ PAINT ].charted, false, 'its chart is not among the fixture\'s pages' );
	const withCaptions = buildCatalog( pages.concat( [ { title: 'Release:' + JAM + '/captions', pageid: 1, data: null } ] ), kept.created );
	assert.equal( withCaptions.byCid[ JAM ].captions, true );
	assert.equal( byCid[ JAM ].captions, false );
} );

test( 'a content warning on the release is carried', () => {
	const warned = itemFrom( { title: 'Release:' + JAM, data: { title: 'x', release_type: 'video', content_warning: 'Flashing lights' } } );
	assert.equal( warned.warning, 'Flashing lights' );
	assert.equal( byCid[ JAM ].warning, null );
} );

test( 'the shelves: songs of a record are on the Songs shelf, not the front one', () => {
	const count = ( key ) => shown( catalog.items, { shelf: key } ).length;
	assert.deepEqual( SHELVES.map( ( s ) => [ s.key, count( s.key ) ] ), [
		[ 'all', 8 ], [ 'video', 5 ], [ 'record', 2 ], [ 'song', 3 ], [ 'blue-railroad', 1 ], [ 'other', 0 ],
	] );
	assert.equal( shown( catalog.items, { shelf: 'no such shelf' } ).length, 8 );
} );

test( 'a search looks at names, pickers, rooms and songs', () => {
	const titles = ( q, shelf ) => shown( catalog.items, { q, shelf } ).map( ( i ) => i.title );
	assert.deepEqual( titles( 'lindsay lou' ), [ byCid[ JAM ].title ] );
	assert.deepEqual( titles( 'RYMAN' ), [ byCid[ RYMAN ].title ] );
	// A song's name finds the song (searching everything looks at songs too) and the record it is on.
	assert.deepEqual( titles( 'silver 44' ).sort(), [ 'Justin Myles Holmes - 4masks (RC1)', 'Silver 44' ] );
	assert.deepEqual( titles( 'silver 44', 'record' ), [ 'Justin Myles Holmes - 4masks (RC1)' ] );
	assert.deepEqual( titles( 'no such thing anywhere' ), [] );
} );

test( 'what Rabbithole can play, and the address that hands it a playlist', () => {
	assert.equal( playsInRabbithole( byCid[ SILVER ] ), true );
	assert.equal( playsInRabbithole( byCid[ REUBENS ] ), true );
	assert.equal( playsInRabbithole( byCid[ JAM ] ), false, 'a video has a stream, not a sound file' );
	assert.deepEqual( songsOf( byCid[ JAM ], byCid ), [] );
	assert.deepEqual( songsOf( byCid[ SILVER ], byCid ), [ { cid: SILVER, title: 'Silver 44' } ] );
	assert.equal( songsOf( byCid[ RECORD ], byCid ).length, 11 );
	assert.equal( rabbitholeLink( [] ), null );
	assert.equal( rabbitholeLink( [ SILVER ] ), `https://pickipedia.xyz/rabbithole/?track=${ SILVER }&play=1` );
	// The list, and the song it starts on: a Rabbithole that doesn't know `tracks` still plays the first.
	const link = new URL( rabbitholeLink( [ PAINT, SILVER, REUBENS ] ) );
	assert.equal( link.searchParams.get( 'track' ), PAINT );
	assert.equal( link.searchParams.get( 'tracks' ), [ PAINT, SILVER, REUBENS ].join( '|' ) );
	assert.equal( link.searchParams.get( 'play' ), '1' );
	assert.equal( rabbitholeRecord( RECORD ), `https://pickipedia.xyz/rabbithole/?record=${ RECORD }&play=1` );
} );

test( 'the playlist: no song twice, moved and taken out without changing the list it was given', () => {
	const a = { cid: 'a', title: 'A' };
	const b = { cid: 'b', title: 'B' };
	const c = { cid: 'c', title: 'C' };
	const list = playlist.add( [], [ a, b ] );
	assert.deepEqual( playlist.add( list, [ b, c, c ] ), [ a, b, c ] );
	assert.deepEqual( list, [ a, b ] );
	assert.deepEqual( playlist.move( [ a, b, c ], 'c', -1 ), [ a, c, b ] );
	const same = [ a, b, c ];
	assert.equal( playlist.move( same, 'a', -1 ), same, 'the first has nowhere earlier to go' );
	assert.equal( playlist.move( same, 'c', 1 ), same );
	assert.deepEqual( playlist.remove( [ a, b, c ], 'b' ), [ a, c ] );
	assert.equal( playlist.has( [ a ], 'a' ), true );
	// What the browser kept, however it came out.
	assert.deepEqual( playlist.read( JSON.stringify( [ a, { title: 'no cid' }, null, { cid: 'd' } ] ) ), [ a, { cid: 'd', title: 'd' } ] );
	assert.deepEqual( playlist.read( 'not json' ), [] );
	assert.deepEqual( playlist.read( '{"cid":"a"}' ), [] );
	assert.deepEqual( playlist.read( null ), [] );
} );

test( 'which encoding of a song a browser gets', () => {
	const encodings = { ogg: 'OGG', flac: 'FLAC' };
	assert.equal( pickEncoding( encodings, () => true ), 'OGG' );
	assert.equal( pickEncoding( encodings, ( type ) => type === 'audio/flac' ), 'FLAC', 'Safari, most of its life' );
	assert.equal( pickEncoding( encodings, () => false ), 'OGG', 'a browser that claims neither is given the smaller' );
	assert.equal( pickEncoding( null, () => true ), null );
} );

test( 'a song sent on its own is found in its folder\'s listing', () => {
	// As delivery-kid's gateway lists Release:QmNogi…: the file, with its own CID in the link beside it.
	const listing = `<a href="/ipfs/${ REUBENS }/metadata.json">metadata.json</a>
		<a href="/ipfs/QmHash?filename=reubens-train.mp3">Qm…</a>
		<a href="/ipfs/${ REUBENS }/reubens-train.mp3">reubens-train.mp3</a>`;
	assert.equal( audioInFolder( listing, REUBENS ), REUBENS + '/reubens-train.mp3' );
	assert.equal( audioInFolder( `<a href="/ipfs/${ REUBENS }/metadata.json">x</a>`, REUBENS ), null );
	assert.equal( audioInFolder( `<a href="/ipfs/other/song.mp3">x</a>`, REUBENS ), null );
} );

test( 'the page\'s own addresses, there and back', () => {
	assert.equal( address(), '/' );
	assert.equal( address( { v: JAM } ), '/?v=' + JAM );
	assert.equal( address( { shelf: 'record' } ), '/?shelf=record' );
	assert.equal( address( { shelf: 'song', q: 'moon factory' } ), '/?shelf=song&q=moon+factory' );
	assert.deepEqual( asked( '?shelf=song&q=moon+factory' ), { v: null, shelf: 'song', q: 'moon factory', t: 0 } );
	assert.deepEqual( asked( '?v=Bafybeiavz2kvaf4rfv7q46hxse4fk2tcqpzm4mgr67jbdqa2wpdarcie5y&t=1:05' ), { v: SQUATS, shelf: 'all', q: '', t: 65 } );
	assert.deepEqual( asked( '?shelf=nonsense' ), { v: null, shelf: 'all', q: '', t: 0 } );
	assert.deepEqual( asked( '' ), { v: null, shelf: 'all', q: '', t: 0 } );
} );

test( 'times, sizes and blocks as a person reads them', () => {
	assert.equal( clock( 78.5 ), '1:19' );
	assert.equal( clock( 3725 ), '1:02:05' );
	assert.equal( clock( 7 ), '0:07' );
	assert.equal( clock( null ), '' );
	const now = Date.parse( '2026-12-11T19:23:00Z' );
	assert.equal( ago( '2026-12-08T18:20:51Z', now ), '3 days ago' );
	assert.equal( ago( '2026-12-11T19:22:40Z', now ), 'just now' );
	assert.equal( ago( '2026-12-11T18:20:00Z', now ), '1 hour ago' );
	assert.equal( ago( '2026-11-13T01:31:02Z', now ), '4 weeks ago' );
	assert.equal( ago( '2026-03-12T03:49:33Z', now ), '9 months ago' );
	assert.equal( ago( '2024-06-01T00:00:00Z', now ), '2 years ago' );
	assert.equal( ago( 'not a date', now ), '' );
	assert.equal( bytes( 192633666 ), '184 MB' );
	assert.equal( bytes( 1015939724 ), '969 MB' );
	assert.equal( bytes( 13506810 ), '12.9 MB' );
	assert.equal( bytes( 0 ), '' );
	assert.equal( blockLabel( 26587204 ), '26,587,204' );
	assert.equal( timecode( '14:32' ), 872 );
	assert.equal( timecode( '1:02:03' ), 3723 );
	assert.equal( timecode( '872' ), 872 );
	assert.equal( timecode( 'soon' ), 0 );
} );

test( 'a release with a torrent has a magnet link too', () => {
	const link = magnet( byCid[ RECORD ] );
	assert.ok( link.startsWith( 'magnet:?xt=urn:btih:09aff716cbea6abca20bc690981334277c12888b&dn=' ) );
	assert.equal( ( link.match( /&tr=/g ) || [] ).length, 4 );
	assert.equal( magnet( { title: 'x' } ), null );
} );

test( 'captions: WebVTT as written, SRT turned into it, anything else nothing', () => {
	assert.equal( toWebVtt( 'WEBVTT\n\n00:01.000 --> 00:02.000\nHello' ), 'WEBVTT\n\n00:01.000 --> 00:02.000\nHello\n' );
	assert.equal( toWebVtt( '1\r\n00:00:01,000 --> 00:00:02,500\r\nHello' ), 'WEBVTT\n\n1\n00:00:01.000 --> 00:00:02.500\nHello\n' );
	assert.equal( toWebVtt( 'Not captions at all' ), '' );
	assert.equal( toWebVtt( undefined ), '' );
} );

test( 'a release with an ensemble opens its bacon graph; one with nobody, or one person, does not', () => {
	assert.equal( baconLink( byCid[ JAM ] ), 'https://pickipedia.xyz/bacon?m=video%3A' + JAM, 'four performers: the night the graph makes of it' );
	assert.equal( baconLink( byCid[ RYMAN ] ), null, 'no performers said' );
	assert.equal( baconLink( { ...byCid[ JAM ], performers: [ 'Kyle Tuttle' ] } ), null, 'one ties nobody to anybody' );
	// A song's chart names its ensemble: the graph has it as a record of its own, or as a cut.
	const charted = buildCatalog( pages.map( ( p ) => ( p.title === 'Release:' + SILVER + '/Metadata'
		? { ...p, data: { ensemble: { 'Justin Holmes': [ 'guitar' ], 'Harry Clark': [ 'mandolin' ] } } } : p ) ), kept.created );
	assert.deepEqual( charted.byCid[ SILVER ].ensemble, [ 'Justin Holmes', 'Harry Clark' ] );
	assert.equal( baconLink( charted.byCid[ SILVER ] ), 'https://pickipedia.xyz/bacon?m=release%3A' + SILVER + '&cut=' + SILVER );
	assert.equal( baconLink( byCid[ SILVER ] ), null, 'the fixture keeps no chart text, so no ensemble' );
	assert.equal( baconLink( { ...byCid[ PAINT ], ensemble: undefined } ), null, 'a catalog kept from before has no ensemble' );
} );
