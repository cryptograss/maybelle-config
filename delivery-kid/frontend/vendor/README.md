# What the front end didn't write itself

Kept here, and served from here, so the page asks nobody else's server for a
script: there is no CDN to be down, to change what it serves, or to learn who
watched what. `../tests/config.test.mjs` holds each file to the hash below.

| File | What | Version | Licence | Hash (sha384) |
|---|---|---|---|---|
| `hls.min.js` | [hls.js](https://github.com/video-dev/hls.js), `dist/hls.min.js` from its npm tarball: plays the HLS streams delivery-kid encodes, in browsers that don't play HLS themselves | 1.7.3 | Apache-2.0 (`hls.js.LICENSE`) | `cciJ0zi8d1uMKC2zJd7jvPY4HQt7W4ByUI/FlMkltvBi31aW61rcpVBhpmW8/NwX` |
| `js-yaml.min.js` | [js-yaml](https://github.com/nodeca/js-yaml), `dist/js-yaml.min.js` from its npm tarball: reads a Release page's YAML | 4.1.1 | MIT (`js-yaml.LICENSE`) | `ZeqCzuWczURac3RacSufGD7oSbzeaX7xxnnOr3PTcYTLx4Av0qBj0kBq7AeCtHLA` |

hls.js is the version, and the file, that PickiPedia's own Release pages load
(`ext.pickipediaReleases.videoPlayer.js` pins it by the same hash), so the two
players meet the same streams with the same code.

To move one: replace the file from the new version's npm tarball
(`npm pack hls.js@<version>`, then `package/dist/hls.min.js`), and put the new
version and hash here and in the test. Then play a video in Chrome, in Firefox
and on an iPhone before asking for the merge.
