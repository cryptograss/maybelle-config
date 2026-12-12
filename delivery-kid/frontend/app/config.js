/**
 * Where delivery-kid's front end reads from. Three hosts, each named once.
 *
 * The playbook names the same three, in the Caddy site that serves this
 * (delivery-kid/ansible/playbook.yml): its Content-Security-Policy lets the
 * page talk to these and to nothing else. tests/config.test.mjs holds the
 * two files to each other.
 */

/** PickiPedia: every Release's page, which is the catalog. */
export const WIKI = 'https://pickipedia.xyz';

/** delivery-kid's IPFS gateway: the streams, the files, the posters. */
export const GATEWAY = 'https://ipfs.delivery-kid.cryptograss.live';

/** Rabbithole, on the wiki's origin. */
export const RABBITHOLE = WIKI + '/rabbithole/';

/** The Release namespace on the wiki. */
export const RELEASE_NS = 3004;
