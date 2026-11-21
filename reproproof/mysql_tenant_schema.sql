-- User-isolated chat tables. Run once in AUTH_DB_URL database as schema administrator.
-- Existing legacy chat tables and accounts are preserved.

CREATE TABLE IF NOT EXISTS `tenant_chat_settings` (`key` VARCHAR(80),value LONGTEXT NOT NULL,principal_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,INDEX(principal_id),PRIMARY KEY(principal_id,`key`)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS `tenant_chats` (id CHAR(32) PRIMARY KEY,title VARCHAR(120) NOT NULL,created_at VARCHAR(40) NOT NULL,updated_at VARCHAR(40) NOT NULL,principal_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,INDEX(principal_id),INDEX chats_recency(updated_at)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS `tenant_messages` (sequence BIGINT AUTO_INCREMENT,id CHAR(32) NOT NULL,chat_id CHAR(32) NOT NULL,role VARCHAR(16) NOT NULL,content LONGTEXT NOT NULL,metadata_json LONGTEXT NOT NULL,created_at VARCHAR(40) NOT NULL,updated_at VARCHAR(40) NOT NULL,principal_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,INDEX(principal_id),UNIQUE(id),INDEX messages_chat_sequence(chat_id,sequence),FOREIGN KEY(chat_id) REFERENCES tenant_chats(id),PRIMARY KEY(principal_id,sequence),INDEX(sequence)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS `tenant_chat_placement` (chat_id CHAR(32) PRIMARY KEY,project_id CHAR(32),trashed_at VARCHAR(40),principal_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,INDEX(principal_id),INDEX chat_project(project_id,trashed_at),FOREIGN KEY(chat_id) REFERENCES tenant_chats(id)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS `tenant_chat_privacy` (chat_id CHAR(32) PRIMARY KEY,private_input INT NOT NULL,principal_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,INDEX(principal_id)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS `tenant_cm_owner` (id VARCHAR(128) PRIMARY KEY,pid BIGINT,principal_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,INDEX(principal_id)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS `tenant_cm_event` (seq BIGINT AUTO_INCREMENT,chat CHAR(32) NOT NULL,owner VARCHAR(128) NOT NULL,kind VARCHAR(80) NOT NULL,at VARCHAR(40) NOT NULL,payload LONGTEXT NOT NULL,principal_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,INDEX(principal_id),INDEX cm_event_run(chat,owner,seq),PRIMARY KEY(principal_id,seq),INDEX(seq)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS `tenant_cm_head` (chat CHAR(32) PRIMARY KEY,version BIGINT NOT NULL,principal_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,INDEX(principal_id),FOREIGN KEY(chat) REFERENCES tenant_chats(id)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS `tenant_cm_turn` (chat CHAR(32),request CHAR(32),body_hash VARCHAR(64),user_id CHAR(32),assistant_id CHAR(32),status VARCHAR(40),receipt LONGTEXT,principal_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,INDEX(principal_id),PRIMARY KEY(chat,request)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS `tenant_cm_item` (id CHAR(32) PRIMARY KEY,chat CHAR(32),kind VARCHAR(40),body LONGTEXT,source CHAR(32),born BIGINT,ended BIGINT,ending VARCHAR(40),replaces CHAR(32),_storage_order BIGINT NOT NULL AUTO_INCREMENT,principal_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,INDEX(principal_id),INDEX cm_item_chat(chat,born),UNIQUE(principal_id,_storage_order),INDEX(_storage_order)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS `tenant_cm_summary` (chat CHAR(32),version BIGINT,`cursor` BIGINT,state_version BIGINT,data LONGTEXT,principal_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,INDEX(principal_id),PRIMARY KEY(chat,version)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS `tenant_cm_task` (id CHAR(32) PRIMARY KEY,chat CHAR(32),sid VARCHAR(128),state_version BIGINT,status VARCHAR(40),progress LONGTEXT,revision VARCHAR(128),request CHAR(32),assistant_id CHAR(32),config LONGTEXT,created DOUBLE,_storage_order BIGINT NOT NULL AUTO_INCREMENT,principal_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,INDEX(principal_id),INDEX cm_task_chat(chat),UNIQUE(principal_id,_storage_order),INDEX(_storage_order)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS `tenant_cm_usage` (chat CHAR(32),request CHAR(32),role VARCHAR(40),body LONGTEXT,principal_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,INDEX(principal_id)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS `tenant_cm_charge` (chat CHAR(32),call_id VARCHAR(128) PRIMARY KEY,owner VARCHAR(128),calls BIGINT,tokens BIGINT,principal_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,INDEX(principal_id)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS `tenant_cm_observation` (chat CHAR(32),task CHAR(32),sid VARCHAR(128),revision VARCHAR(128),state_version BIGINT,ref LONGTEXT,step BIGINT,_storage_order BIGINT NOT NULL AUTO_INCREMENT,principal_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,INDEX(principal_id),PRIMARY KEY(task,step),UNIQUE(principal_id,_storage_order),INDEX(_storage_order)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS `tenant_cm_reserve` (chat CHAR(32),owner VARCHAR(128),cap BIGINT,tokens BIGINT,principal_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,INDEX(principal_id),PRIMARY KEY(chat,owner)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS `tenant_cm_inflight_detail` (ticket CHAR(32) PRIMARY KEY,pid BIGINT,run VARCHAR(128),input_bound BIGINT,principal_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,INDEX(principal_id)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE OR REPLACE VIEW tenant_active_chats AS SELECT c.*,p.project_id FROM tenant_chats c LEFT JOIN tenant_chat_placement p ON c.id=p.chat_id WHERE p.trashed_at IS NULL;
