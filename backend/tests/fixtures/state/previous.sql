-- SPDX-License-Identifier: AGPL-3.0-only
-- migrations:test (T-05): state.sqlite of the previous release (schema + fake data, no real secret).
-- Release 0.0.0 has no earlier state schema, so this is revision 0001; replace it with a dump of the
-- released head when a release ships (docs/development/gates.md, migrations:test).
BEGIN TRANSACTION;
CREATE TABLE alembic_version (
	version_num VARCHAR(32) NOT NULL, 
	CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)
);
INSERT INTO "alembic_version" VALUES('0001');
CREATE TABLE settings (
	"key" TEXT NOT NULL, 
	value TEXT NOT NULL, 
	updated_at TEXT NOT NULL, 
	PRIMARY KEY ("key")
);
INSERT INTO "settings" VALUES('fixture.alpha','"one"','2026-10-30T21:10:00Z');
INSERT INTO "settings" VALUES('fixture.beta','{"n": 2}','2026-10-30T21:10:00Z');
CREATE TABLE vault_records (
	record_id TEXT NOT NULL, 
	key_id TEXT NOT NULL, 
	wrapped_key BLOB NOT NULL, 
	ciphertext BLOB NOT NULL, 
	version INTEGER NOT NULL, 
	PRIMARY KEY (record_id)
);
INSERT INTO "vault_records" VALUES('connection:demo-1','fixture',X'AAAAAAAAAAAAAAAA',X'BBBBBBBBBBBBBBBB',1);
INSERT INTO "vault_records" VALUES('connection:demo-2','fixture',X'CCCCCCCC',X'DDDDDDDD',1);
CREATE INDEX ix_vault_records_key_id ON vault_records (key_id);
COMMIT;
