\set ON_ERROR_STOP on
\getenv web WEB_DB_PASSWORD
\getenv validator VALIDATOR_DB_PASSWORD
\getenv audit AUDIT_DB_PASSWORD
\getenv router ROUTER_DB_PASSWORD
BEGIN;
CREATE ROLE fg_web LOGIN PASSWORD :'web';
CREATE ROLE fg_validator LOGIN PASSWORD :'validator';
CREATE ROLE fg_audit LOGIN PASSWORD :'audit';
CREATE ROLE fg_router LOGIN PASSWORD :'router';
CREATE SCHEMA formatguard_web AUTHORIZATION fg_web;
CREATE SCHEMA fg_validator AUTHORIZATION fg_validator;
CREATE SCHEMA fg_audit AUTHORIZATION fg_audit;
CREATE SCHEMA fg_router AUTHORIZATION fg_router;
ALTER ROLE fg_router SET search_path = fg_router, fg_validator;
GRANT USAGE ON SCHEMA fg_validator TO fg_router;
SET ROLE fg_validator;
CREATE TABLE fg_validator.validation_rules (
 singleton BOOLEAN PRIMARY KEY DEFAULT true CHECK(singleton),
 version INTEGER NOT NULL, max_value INTEGER NOT NULL, txt_max_lines INTEGER NOT NULL);
-- FOR SHARE requires UPDATE on one column. The sole key can only be true.
GRANT SELECT, UPDATE(singleton) ON fg_validator.validation_rules TO fg_router;
COMMIT;
