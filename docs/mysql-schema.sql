CREATE DATABASE IF NOT EXISTS bonusradar
  DEFAULT CHARACTER SET utf8mb4
  DEFAULT COLLATE utf8mb4_unicode_ci;

USE bonusradar;

SET NAMES utf8mb4;
SET FOREIGN_KEY_CHECKS = 0;

CREATE TABLE IF NOT EXISTS wool_activities (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  title VARCHAR(255) NOT NULL,
  summary TEXT,
  content LONGTEXT,
  source_url TEXT,
  source_type VARCHAR(64),
  source_note TEXT,
  deep_link TEXT,
  landing_page_url TEXT,
  image_url TEXT,
  image_asset_id BIGINT UNSIGNED,
  activity_type VARCHAR(32) NOT NULL DEFAULT 'bank',
  event_type_code VARCHAR(32) NOT NULL,
  issuer_bank_code VARCHAR(64) NOT NULL,
  issuer_bank_name VARCHAR(128),
  card_network_code VARCHAR(32) NOT NULL,
  card_network_name VARCHAR(128),
  card_product_code VARCHAR(64),
  card_product_name VARCHAR(128),
  card_level_requirement VARCHAR(32),
  card_type_restriction VARCHAR(16),
  country_code VARCHAR(16),
  region_code VARCHAR(32),
  reward_detail TEXT,
  estimated_value_amount DECIMAL(12,2),
  claim_reminder_enabled TINYINT NOT NULL DEFAULT 0,
  claim_delay_days INT,
  claim_release_time VARCHAR(16),
  claim_notify_at DATETIME(3),
  claim_starts_at DATETIME(3),
  claim_note TEXT,
  participation_condition TEXT,
  participation_steps TEXT,
  risk_tip TEXT,
  value_score TINYINT,
  urgency_level_code VARCHAR(16) NOT NULL,
  tags VARCHAR(255),
  raw_data LONGTEXT,
  issuer_entity VARCHAR(64),
  issuer_group VARCHAR(64),
  card_network VARCHAR(32),
  card_product VARCHAR(64),
  card_type_constraint VARCHAR(16),
  card_level_min VARCHAR(32),
  normalization_status VARCHAR(32),
  normalization_confidence DECIMAL(5,2),
  normalization_version VARCHAR(32),
  normalized_at DATETIME(3),
  start_at DATETIME(3) NOT NULL,
  end_at DATETIME(3) NOT NULL,
  lifecycle_status SMALLINT NOT NULL,
  verification_status SMALLINT NOT NULL,
  review_note TEXT,
  created_by VARCHAR(255) NOT NULL,
  reviewed_by VARCHAR(255),
  published_at DATETIME(3),
  offline_at DATETIME(3),
  deleted_at DATETIME(3),
  created_at DATETIME(3) NOT NULL,
  updated_at DATETIME(3) NOT NULL,
  PRIMARY KEY (id),
  KEY idx_wool_activities_status (lifecycle_status, verification_status, updated_at),
  KEY idx_wool_activities_match_dims (activity_type, issuer_bank_code, card_network_code, card_product_code, event_type_code),
  KEY idx_wool_activities_time_range (start_at, end_at),
  KEY idx_wool_activities_created_by (created_by, updated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS file_assets (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  storage_backend VARCHAR(32) NOT NULL,
  bucket_name VARCHAR(255),
  object_key VARCHAR(512) NOT NULL,
  file_category VARCHAR(64) NOT NULL,
  original_filename VARCHAR(255) NOT NULL,
  content_type VARCHAR(128) NOT NULL,
  size_bytes BIGINT UNSIGNED NOT NULL,
  md5_hex CHAR(32) NOT NULL,
  created_by VARCHAR(255),
  created_at DATETIME(3) NOT NULL,
  updated_at DATETIME(3) NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uniq_file_assets_object_key (object_key),
  KEY idx_file_assets_category_created (file_category, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS wool_activity_status_logs (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  activity_id BIGINT UNSIGNED NOT NULL,
  from_status SMALLINT,
  to_status SMALLINT NOT NULL,
  reason_code VARCHAR(32) NOT NULL,
  reason_detail TEXT,
  operator_user_id VARCHAR(255),
  created_at DATETIME(3) NOT NULL,
  PRIMARY KEY (id),
  KEY idx_wool_activity_status_logs_activity_created (activity_id, created_at),
  CONSTRAINT fk_wool_activity_status_logs_activity
    FOREIGN KEY (activity_id) REFERENCES wool_activities(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS activity_recall_keys (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  activity_id BIGINT UNSIGNED NOT NULL,
  activity_type VARCHAR(32) NOT NULL,
  key_type VARCHAR(64) NOT NULL,
  key_value VARCHAR(255) NOT NULL,
  created_at DATETIME(3) NOT NULL,
  PRIMARY KEY (id),
  KEY idx_activity_recall_keys_lookup (activity_type, key_type, key_value, activity_id),
  CONSTRAINT fk_activity_recall_keys_activity
    FOREIGN KEY (activity_id) REFERENCES wool_activities(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS users (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_uid VARCHAR(64) NOT NULL,
  email VARCHAR(255) NOT NULL,
  email_verified TINYINT NOT NULL DEFAULT 0,
  status SMALLINT NOT NULL,
  push_email_enabled TINYINT NOT NULL DEFAULT 0,
  push_min_value_amount DECIMAL(12,2),
  activity_submission_permission VARCHAR(32) NOT NULL DEFAULT 'submit_only',
  pending_email VARCHAR(255),
  pending_email_verified TINYINT NOT NULL DEFAULT 0,
  closed_at DATETIME(3),
  deleted_at DATETIME(3),
  created_at DATETIME(3) NOT NULL,
  updated_at DATETIME(3) NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uniq_users_user_uid (user_uid),
  UNIQUE KEY uniq_users_email (email),
  KEY idx_users_status_updated (status, updated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS account_status_logs (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id BIGINT UNSIGNED NOT NULL,
  from_status SMALLINT,
  to_status SMALLINT NOT NULL,
  reason_code VARCHAR(32) NOT NULL,
  operator_user_id VARCHAR(255),
  created_at DATETIME(3) NOT NULL,
  PRIMARY KEY (id),
  KEY idx_account_status_logs_user_created (user_id, created_at),
  CONSTRAINT fk_account_status_logs_user
    FOREIGN KEY (user_id) REFERENCES users(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS resend_webhook_events (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  svix_id VARCHAR(255) NOT NULL,
  svix_timestamp VARCHAR(64) NOT NULL,
  event_type VARCHAR(128) NOT NULL,
  resend_email_id VARCHAR(255),
  payload JSON NOT NULL,
  received_at DATETIME(3) NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uniq_resend_webhook_events_svix_id (svix_id),
  KEY idx_resend_webhook_events_type_received (event_type, received_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS email_send_logs (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  provider VARCHAR(32) NOT NULL,
  scene VARCHAR(64) NOT NULL,
  recipient_email VARCHAR(255) NOT NULL,
  recipient_email_masked VARCHAR(255) NOT NULL,
  subject VARCHAR(255),
  status VARCHAR(32) NOT NULL,
  resend_email_id VARCHAR(255),
  error_code VARCHAR(128),
  error_message TEXT,
  last_webhook_event VARCHAR(128),
  created_at DATETIME(3) NOT NULL,
  updated_at DATETIME(3) NOT NULL,
  PRIMARY KEY (id),
  KEY idx_email_send_logs_created (created_at),
  KEY idx_email_send_logs_resend_email_id (resend_email_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS verification_codes (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  email VARCHAR(255) NOT NULL,
  scene VARCHAR(64) NOT NULL,
  code_hash CHAR(64) NOT NULL,
  expires_at DATETIME(3) NOT NULL,
  attempt_count INT NOT NULL DEFAULT 0,
  consumed_at DATETIME(3),
  last_sent_at DATETIME(3),
  locked_at DATETIME(3),
  created_at DATETIME(3) NOT NULL,
  updated_at DATETIME(3) NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uniq_verification_codes_email_scene (email, scene),
  KEY idx_verification_codes_expires_at (expires_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS auth_challenges (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  email VARCHAR(255) NOT NULL,
  user_uid VARCHAR(64),
  intent VARCHAR(64) NOT NULL,
  token_hash CHAR(64) NOT NULL,
  redirect_to TEXT,
  email_send_log_id BIGINT UNSIGNED,
  expires_at DATETIME(3) NOT NULL,
  consumed_at DATETIME(3),
  created_at DATETIME(3) NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uniq_auth_challenges_token_hash (token_hash),
  KEY idx_auth_challenges_email_intent_created (email, intent, created_at),
  KEY idx_auth_challenges_expires_at (expires_at),
  CONSTRAINT fk_auth_challenges_email_log
    FOREIGN KEY (email_send_log_id) REFERENCES email_send_logs(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS auth_sessions (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  session_token_hash CHAR(64) NOT NULL,
  user_uid VARCHAR(64) NOT NULL,
  session_type VARCHAR(32) NOT NULL,
  status VARCHAR(32) NOT NULL,
  created_at DATETIME(3) NOT NULL,
  expires_at DATETIME(3) NOT NULL,
  revoked_at DATETIME(3),
  last_seen_at DATETIME(3),
  ip_address VARCHAR(64),
  user_agent TEXT,
  PRIMARY KEY (id),
  UNIQUE KEY uniq_auth_sessions_token_hash (session_token_hash),
  KEY idx_auth_sessions_user_type_status (user_uid, session_type, status),
  KEY idx_auth_sessions_expires_at (expires_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS admin_users (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  email VARCHAR(255) NOT NULL,
  password_hash VARCHAR(255) NOT NULL,
  status VARCHAR(32) NOT NULL,
  role VARCHAR(64) NOT NULL,
  last_login_at DATETIME(3),
  created_at DATETIME(3) NOT NULL,
  updated_at DATETIME(3) NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uniq_admin_users_email (email),
  KEY idx_admin_users_status_role (status, role)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS dictionary_items (
  dict_type VARCHAR(32) NOT NULL,
  code VARCHAR(64) NOT NULL,
  display_name VARCHAR(128) NOT NULL,
  is_active TINYINT NOT NULL DEFAULT 1,
  sort_order INT NOT NULL DEFAULT 0,
  created_at DATETIME(3) NOT NULL,
  updated_at DATETIME(3) NOT NULL,
  PRIMARY KEY (dict_type, code),
  KEY idx_dictionary_items_type_active (dict_type, is_active, display_name, code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS cards (
  code VARCHAR(64) NOT NULL,
  display_name VARCHAR(128) NOT NULL,
  normalized_key VARCHAR(255) NOT NULL,
  issuer_code VARCHAR(64) NOT NULL,
  issuer_group VARCHAR(64),
  network_code VARCHAR(32),
  product_code VARCHAR(64),
  country_code VARCHAR(16),
  region_code VARCHAR(32),
  card_level_code VARCHAR(32),
  card_type_code VARCHAR(32),
  is_active TINYINT NOT NULL DEFAULT 1,
  created_at DATETIME(3) NOT NULL,
  updated_at DATETIME(3) NOT NULL,
  PRIMARY KEY (code),
  UNIQUE KEY uniq_cards_normalized_key (normalized_key),
  KEY idx_cards_issuer (issuer_code, is_active),
  KEY idx_cards_network (network_code, is_active)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS catalog_aliases (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  target_type VARCHAR(32) NOT NULL,
  target_code VARCHAR(64) NOT NULL,
  alias_text VARCHAR(255) NOT NULL,
  normalized_alias VARCHAR(255) NOT NULL,
  created_by VARCHAR(255),
  created_at DATETIME(3) NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uniq_catalog_aliases_target_alias (target_type, normalized_alias),
  KEY idx_catalog_aliases_lookup (target_type, normalized_alias),
  KEY idx_catalog_aliases_target (target_type, target_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS card_catalog_candidates (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  target_type VARCHAR(32) NOT NULL,
  input_text VARCHAR(255) NOT NULL,
  normalized_input VARCHAR(255) NOT NULL,
  status VARCHAR(32) NOT NULL DEFAULT 'pending',
  occurrence_count INT NOT NULL DEFAULT 1,
  first_seen_at DATETIME(3) NOT NULL,
  last_seen_at DATETIME(3) NOT NULL,
  last_source VARCHAR(64),
  resolved_target_code VARCHAR(64),
  resolved_alias_id BIGINT UNSIGNED,
  reviewed_by VARCHAR(255),
  reviewed_at DATETIME(3),
  ignored_reason TEXT,
  PRIMARY KEY (id),
  UNIQUE KEY uniq_card_catalog_candidates_target_input (target_type, normalized_input),
  KEY idx_card_catalog_candidates_status (status, last_seen_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS user_cards (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id VARCHAR(64) NOT NULL,
  activity_type VARCHAR(32) NOT NULL DEFAULT 'bank',
  raw_data LONGTEXT,
  card_code VARCHAR(64) NOT NULL,
  card_product VARCHAR(255),
  normalization_status VARCHAR(32),
  normalization_confidence DECIMAL(5,2),
  normalization_version VARCHAR(32),
  normalized_at DATETIME(3),
  alias VARCHAR(255),
  is_deleted TINYINT NOT NULL DEFAULT 0,
  created_at DATETIME(3) NOT NULL,
  updated_at DATETIME(3) NOT NULL,
  deleted_at DATETIME(3),
  PRIMARY KEY (id),
  KEY idx_user_cards_lookup (user_id, activity_type, card_code, is_deleted),
  KEY idx_user_cards_user_updated (user_id, is_deleted, updated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS user_entity_recall_keys (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id VARCHAR(64) NOT NULL,
  user_entity_id BIGINT UNSIGNED NOT NULL,
  activity_type VARCHAR(32) NOT NULL,
  key_type VARCHAR(64) NOT NULL,
  key_value VARCHAR(255) NOT NULL,
  created_at DATETIME(3) NOT NULL,
  PRIMARY KEY (id),
  KEY idx_user_entity_recall_keys_lookup (activity_type, key_type, key_value, user_entity_id),
  KEY idx_user_entity_recall_keys_user (user_id, activity_type, user_entity_id),
  CONSTRAINT fk_user_entity_recall_keys_card
    FOREIGN KEY (user_entity_id) REFERENCES user_cards(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS user_activity_matches (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id VARCHAR(64) NOT NULL,
  activity_type VARCHAR(32) NOT NULL,
  source_user_entity_id BIGINT UNSIGNED NOT NULL,
  activity_id BIGINT UNSIGNED NOT NULL,
  eligible TINYINT NOT NULL,
  match_score INT,
  confidence_score DECIMAL(5,2),
  failed_constraint_codes_json JSON,
  passed_constraint_codes_json JSON,
  explanation_codes_json JSON,
  rule_version VARCHAR(32) NOT NULL,
  computed_at DATETIME(3) NOT NULL,
  invalidated_at DATETIME(3),
  PRIMARY KEY (id),
  KEY idx_user_activity_matches_user (user_id, activity_type, eligible, invalidated_at),
  CONSTRAINT fk_user_activity_matches_activity
    FOREIGN KEY (activity_id) REFERENCES wool_activities(id),
  CONSTRAINT fk_user_activity_matches_card
    FOREIGN KEY (source_user_entity_id) REFERENCES user_cards(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS activity_push_dispatches (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  activity_id BIGINT UNSIGNED NOT NULL,
  user_id VARCHAR(64) NOT NULL,
  email_log_id BIGINT UNSIGNED,
  sent_at DATETIME(3) NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uniq_activity_push_dispatches_activity_user (activity_id, user_id),
  KEY idx_activity_push_dispatches_activity (activity_id, sent_at),
  CONSTRAINT fk_activity_push_dispatches_activity
    FOREIGN KEY (activity_id) REFERENCES wool_activities(id),
  CONSTRAINT fk_activity_push_dispatches_email_log
    FOREIGN KEY (email_log_id) REFERENCES email_send_logs(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS activity_claim_dispatches (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  activity_id BIGINT UNSIGNED NOT NULL,
  user_id VARCHAR(64) NOT NULL,
  email_log_id BIGINT UNSIGNED,
  sent_at DATETIME(3) NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uniq_activity_claim_dispatches_activity_user (activity_id, user_id),
  KEY idx_activity_claim_dispatches_activity (activity_id, sent_at),
  CONSTRAINT fk_activity_claim_dispatches_activity
    FOREIGN KEY (activity_id) REFERENCES wool_activities(id),
  CONSTRAINT fk_activity_claim_dispatches_email_log
    FOREIGN KEY (email_log_id) REFERENCES email_send_logs(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

SET FOREIGN_KEY_CHECKS = 1;
