-- Run once in the same database as app_user/auth_session, as a schema administrator.
CREATE TABLE IF NOT EXISTS auth_principal (
 id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
 kind VARCHAR(16) NOT NULL,
 user_id BIGINT UNIQUE,
 created_at DATETIME(6) NOT NULL,
 FOREIGN KEY (user_id) REFERENCES app_user(id) ON DELETE CASCADE
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS auth_key_identity (
 fingerprint CHAR(64) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
 principal_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 provider VARCHAR(32) NOT NULL,
 FOREIGN KEY (principal_id) REFERENCES auth_principal(id) ON DELETE CASCADE
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS auth_app_session (
 token_hash CHAR(64) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
 principal_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 credential_ref CHAR(32) CHARACTER SET ascii COLLATE ascii_bin,
 model_id VARCHAR(160) NOT NULL,
 created_at DATETIME(6) NOT NULL,
 expires_at DATETIME(6) NOT NULL,
 FOREIGN KEY (principal_id) REFERENCES auth_principal(id) ON DELETE CASCADE,
 INDEX auth_app_expiry(expires_at), INDEX auth_app_principal(principal_id)
) ENGINE=InnoDB;
