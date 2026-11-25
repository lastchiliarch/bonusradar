CREATE DATABASE IF NOT EXISTS `cardwool`
  DEFAULT CHARACTER SET utf8mb4
  DEFAULT COLLATE utf8mb4_0900_ai_ci;

USE `cardwool`;

CREATE TABLE IF NOT EXISTS `card_products` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `issuer_bank_code` VARCHAR(64) NOT NULL,
  `country_code` VARCHAR(16) NOT NULL,
  `region_code` VARCHAR(32) NOT NULL,
  `card_network_code` VARCHAR(32) NOT NULL,
  `product_code` VARCHAR(64) NOT NULL,
  `product_name` VARCHAR(128) NOT NULL,
  `product_nickname` VARCHAR(64) DEFAULT NULL,
  `aliases` JSON DEFAULT NULL,
  `is_active` TINYINT(1) NOT NULL DEFAULT 1,
  `created_at` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  `updated_at` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_card_products_product_code` (`product_code`),
  KEY `idx_card_products_bank_geo_network` (`issuer_bank_code`, `country_code`, `region_code`, `card_network_code`),
  KEY `idx_card_products_product_nickname` (`product_nickname`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS `users` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `email` VARCHAR(255) NOT NULL,
  `username` VARCHAR(64) NOT NULL,
  `password_hash` VARCHAR(255) NOT NULL,
  `status` VARCHAR(32) NOT NULL DEFAULT 'active',
  `timezone` VARCHAR(64) DEFAULT NULL,
  `last_login_at` DATETIME(3) DEFAULT NULL,
  `created_at` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  `updated_at` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_users_email` (`email`),
  UNIQUE KEY `uk_users_username` (`username`),
  KEY `idx_users_status_created_at` (`status`, `created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS `user_cards` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `user_id` BIGINT UNSIGNED NOT NULL,
  `country_code` VARCHAR(16) NOT NULL,
  `region_code` VARCHAR(32) NOT NULL,
  `issuer_bank_code` VARCHAR(64) NOT NULL,
  `card_network_code` VARCHAR(32) NOT NULL,
  `card_product_id` BIGINT UNSIGNED DEFAULT NULL,
  `card_product_code` VARCHAR(64) DEFAULT NULL,
  `card_product_name` VARCHAR(128) DEFAULT NULL,
  `card_product_nickname` VARCHAR(64) DEFAULT NULL,
  `is_active` TINYINT(1) NOT NULL DEFAULT 1,
  `deleted_at` DATETIME(3) DEFAULT NULL,
  `created_at` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  `updated_at` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (`id`),
  KEY `idx_user_cards_user_active` (`user_id`, `is_active`),
  KEY `idx_user_cards_geo_bank_network` (`country_code`, `region_code`, `issuer_bank_code`, `card_network_code`),
  KEY `idx_user_cards_product_active` (`card_product_id`, `is_active`),
  KEY `idx_user_cards_product_code` (`card_product_code`),
  CONSTRAINT `fk_user_cards_user` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`),
  CONSTRAINT `fk_user_cards_card_product` FOREIGN KEY (`card_product_id`) REFERENCES `card_products` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS `user_interests` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `user_id` BIGINT UNSIGNED NOT NULL,
  `country_code` VARCHAR(16) DEFAULT NULL,
  `region_code` VARCHAR(32) DEFAULT NULL,
  `issuer_bank_code` VARCHAR(64) DEFAULT NULL,
  `card_network_code` VARCHAR(32) DEFAULT NULL,
  `card_product_id` BIGINT UNSIGNED DEFAULT NULL,
  `card_product_code` VARCHAR(64) DEFAULT NULL,
  `event_type_code` VARCHAR(32) DEFAULT NULL,
  `enabled` TINYINT(1) NOT NULL DEFAULT 1,
  `created_at` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  `updated_at` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (`id`),
  KEY `idx_user_interests_user_enabled` (`user_id`, `enabled`),
  KEY `idx_user_interests_match_dims` (`country_code`, `region_code`, `issuer_bank_code`, `card_network_code`, `card_product_code`, `event_type_code`),
  CONSTRAINT `fk_user_interests_user` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`),
  CONSTRAINT `fk_user_interests_card_product` FOREIGN KEY (`card_product_id`) REFERENCES `card_products` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS `user_push_channels` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `user_id` BIGINT UNSIGNED NOT NULL,
  `channel` VARCHAR(32) NOT NULL,
  `target_value` VARCHAR(255) NOT NULL,
  `is_enabled` TINYINT(1) NOT NULL DEFAULT 1,
  `is_verified` TINYINT(1) NOT NULL DEFAULT 0,
  `last_success_at` DATETIME(3) DEFAULT NULL,
  `last_failure_at` DATETIME(3) DEFAULT NULL,
  `last_error_code` VARCHAR(64) DEFAULT NULL,
  `created_at` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  `updated_at` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_user_push_channels_user_channel` (`user_id`, `channel`),
  KEY `idx_user_push_channels_status` (`user_id`, `channel`, `is_enabled`, `is_verified`),
  CONSTRAINT `fk_user_push_channels_user` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS `activities` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `title` VARCHAR(255) NOT NULL,
  `summary` TEXT,
  `content` TEXT,
  `source_url` TEXT,
  `deep_link` TEXT,
  `event_type_code` VARCHAR(32) NOT NULL,
  `country_code` VARCHAR(16) DEFAULT NULL,
  `region_code` VARCHAR(32) DEFAULT NULL,
  `issuer_bank_code` VARCHAR(64) DEFAULT NULL,
  `card_network_code` VARCHAR(32) DEFAULT NULL,
  `card_product_id` BIGINT UNSIGNED DEFAULT NULL,
  `card_product_code` VARCHAR(64) DEFAULT NULL,
  `card_product_nickname` VARCHAR(64) DEFAULT NULL,
  `start_at` DATETIME(3) NOT NULL,
  `end_at` DATETIME(3) NOT NULL,
  `status` VARCHAR(32) NOT NULL DEFAULT 'pending_review',
  `review_status` VARCHAR(32) NOT NULL DEFAULT 'pending',
  `review_note` TEXT,
  `submitted_by_user_id` BIGINT UNSIGNED DEFAULT NULL,
  `reviewed_by_user_id` BIGINT UNSIGNED DEFAULT NULL,
  `reviewed_at` DATETIME(3) DEFAULT NULL,
  `published_at` DATETIME(3) DEFAULT NULL,
  `candidate_user_count` INT NOT NULL DEFAULT 0,
  `precise_target_count` INT NOT NULL DEFAULT 0,
  `push_scope` VARCHAR(32) DEFAULT NULL,
  `invalid_vote_count` INT NOT NULL DEFAULT 0,
  `expired_vote_count` INT NOT NULL DEFAULT 0,
  `created_at` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  `updated_at` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (`id`),
  KEY `idx_activities_status_review_publish` (`status`, `review_status`, `published_at`),
  KEY `idx_activities_match_dims` (`country_code`, `region_code`, `issuer_bank_code`, `card_network_code`, `card_product_code`, `event_type_code`),
  KEY `idx_activities_end_at` (`end_at`),
  KEY `idx_activities_submitted_by` (`submitted_by_user_id`),
  CONSTRAINT `fk_activities_card_product` FOREIGN KEY (`card_product_id`) REFERENCES `card_products` (`id`),
  CONSTRAINT `fk_activities_submitted_by` FOREIGN KEY (`submitted_by_user_id`) REFERENCES `users` (`id`),
  CONSTRAINT `fk_activities_reviewed_by` FOREIGN KEY (`reviewed_by_user_id`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS `activity_match_keys` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `activity_id` BIGINT UNSIGNED NOT NULL,
  `key_type` VARCHAR(32) NOT NULL,
  `key_value` VARCHAR(128) NOT NULL,
  `created_at` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_activity_match_keys_unique` (`activity_id`, `key_type`, `key_value`),
  KEY `idx_activity_match_keys_key` (`key_type`, `key_value`),
  CONSTRAINT `fk_activity_match_keys_activity` FOREIGN KEY (`activity_id`) REFERENCES `activities` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS `user_match_profiles` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `user_id` BIGINT UNSIGNED NOT NULL,
  `country_code` VARCHAR(16) DEFAULT NULL,
  `region_code` VARCHAR(32) DEFAULT NULL,
  `issuer_bank_code` VARCHAR(64) DEFAULT NULL,
  `card_network_code` VARCHAR(32) DEFAULT NULL,
  `card_product_id` BIGINT UNSIGNED DEFAULT NULL,
  `card_product_code` VARCHAR(64) DEFAULT NULL,
  `card_product_nickname` VARCHAR(64) DEFAULT NULL,
  `event_type_code` VARCHAR(32) DEFAULT NULL,
  `email_enabled` TINYINT(1) NOT NULL DEFAULT 0,
  `bark_enabled` TINYINT(1) NOT NULL DEFAULT 0,
  `is_active` TINYINT(1) NOT NULL DEFAULT 1,
  `refreshed_at` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  `created_at` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  `updated_at` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (`id`),
  KEY `idx_user_match_profiles_user_active` (`user_id`, `is_active`),
  KEY `idx_user_match_profiles_match_dims` (`country_code`, `region_code`, `issuer_bank_code`, `card_network_code`, `card_product_code`),
  KEY `idx_user_match_profiles_event_type` (`event_type_code`),
  KEY `idx_user_match_profiles_channel_state` (`email_enabled`, `bark_enabled`, `is_active`),
  CONSTRAINT `fk_user_match_profiles_user` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`),
  CONSTRAINT `fk_user_match_profiles_card_product` FOREIGN KEY (`card_product_id`) REFERENCES `card_products` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS `activity_target_users` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `activity_id` BIGINT UNSIGNED NOT NULL,
  `user_id` BIGINT UNSIGNED NOT NULL,
  `source_profile_id` BIGINT UNSIGNED DEFAULT NULL,
  `match_score` INT NOT NULL DEFAULT 0,
  `hard_match_passed` TINYINT(1) NOT NULL DEFAULT 0,
  `card_product_match` TINYINT(1) NOT NULL DEFAULT 0,
  `event_type_match` TINYINT(1) NOT NULL DEFAULT 0,
  `email_eligible` TINYINT(1) NOT NULL DEFAULT 0,
  `bark_eligible` TINYINT(1) NOT NULL DEFAULT 0,
  `eligibility_status` VARCHAR(32) NOT NULL DEFAULT 'eligible',
  `excluded_reason` VARCHAR(64) DEFAULT NULL,
  `invalidated_by_event` VARCHAR(64) DEFAULT NULL,
  `invalidated_at` DATETIME(3) DEFAULT NULL,
  `calculated_at` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_activity_target_users_activity_user` (`activity_id`, `user_id`),
  KEY `idx_activity_target_users_hard_match` (`activity_id`, `hard_match_passed`),
  KEY `idx_activity_target_users_channels` (`activity_id`, `email_eligible`, `bark_eligible`),
  KEY `idx_activity_target_users_user_calculated` (`user_id`, `calculated_at`),
  CONSTRAINT `fk_activity_target_users_activity` FOREIGN KEY (`activity_id`) REFERENCES `activities` (`id`),
  CONSTRAINT `fk_activity_target_users_user` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`),
  CONSTRAINT `fk_activity_target_users_profile` FOREIGN KEY (`source_profile_id`) REFERENCES `user_match_profiles` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS `push_jobs` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `activity_id` BIGINT UNSIGNED NOT NULL,
  `channel` VARCHAR(32) NOT NULL,
  `scope_type` VARCHAR(32) NOT NULL,
  `recipient_count` INT NOT NULL DEFAULT 0,
  `rate_limit_per_minute` INT DEFAULT NULL,
  `status` VARCHAR(32) NOT NULL DEFAULT 'pending',
  `scheduled_at` DATETIME(3) DEFAULT NULL,
  `started_at` DATETIME(3) DEFAULT NULL,
  `finished_at` DATETIME(3) DEFAULT NULL,
  `created_by_user_id` BIGINT UNSIGNED DEFAULT NULL,
  `created_at` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  `updated_at` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (`id`),
  KEY `idx_push_jobs_status_channel_schedule` (`status`, `channel`, `scheduled_at`),
  KEY `idx_push_jobs_activity_channel` (`activity_id`, `channel`),
  CONSTRAINT `fk_push_jobs_activity` FOREIGN KEY (`activity_id`) REFERENCES `activities` (`id`),
  CONSTRAINT `fk_push_jobs_created_by` FOREIGN KEY (`created_by_user_id`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS `push_deliveries` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `push_job_id` BIGINT UNSIGNED NOT NULL,
  `activity_id` BIGINT UNSIGNED NOT NULL,
  `user_id` BIGINT UNSIGNED DEFAULT NULL,
  `channel` VARCHAR(32) NOT NULL,
  `target_value` VARCHAR(255) DEFAULT NULL,
  `status` VARCHAR(32) NOT NULL DEFAULT 'pending',
  `scheduled_at` DATETIME(3) NOT NULL,
  `available_at` DATETIME(3) NOT NULL,
  `sent_at` DATETIME(3) DEFAULT NULL,
  `retry_count` INT NOT NULL DEFAULT 0,
  `dedupe_key` VARCHAR(128) NOT NULL,
  `error_code` VARCHAR(64) DEFAULT NULL,
  `error_message` TEXT,
  `created_at` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  `updated_at` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_push_deliveries_dedupe_key` (`dedupe_key`),
  KEY `idx_push_deliveries_status_channel_available` (`status`, `channel`, `available_at`),
  KEY `idx_push_deliveries_user_channel_sent` (`user_id`, `channel`, `sent_at`),
  KEY `idx_push_deliveries_activity_channel` (`activity_id`, `channel`),
  CONSTRAINT `fk_push_deliveries_job` FOREIGN KEY (`push_job_id`) REFERENCES `push_jobs` (`id`),
  CONSTRAINT `fk_push_deliveries_activity` FOREIGN KEY (`activity_id`) REFERENCES `activities` (`id`),
  CONSTRAINT `fk_push_deliveries_user` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS `activity_verifications` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `activity_id` BIGINT UNSIGNED NOT NULL,
  `user_id` BIGINT UNSIGNED NOT NULL,
  `result` VARCHAR(32) NOT NULL,
  `comment` TEXT,
  `created_at` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  `updated_at` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_activity_verifications_activity_user` (`activity_id`, `user_id`),
  KEY `idx_activity_verifications_result` (`activity_id`, `result`),
  KEY `idx_activity_verifications_user_created` (`user_id`, `created_at`),
  CONSTRAINT `fk_activity_verifications_activity` FOREIGN KEY (`activity_id`) REFERENCES `activities` (`id`),
  CONSTRAINT `fk_activity_verifications_user` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS `activity_status_logs` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `activity_id` BIGINT UNSIGNED NOT NULL,
  `from_status` VARCHAR(32) DEFAULT NULL,
  `to_status` VARCHAR(32) NOT NULL,
  `reason_code` VARCHAR(32) NOT NULL,
  `reason_detail` TEXT,
  `operator_user_id` BIGINT UNSIGNED DEFAULT NULL,
  `created_at` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (`id`),
  KEY `idx_activity_status_logs_activity_created` (`activity_id`, `created_at`),
  CONSTRAINT `fk_activity_status_logs_activity` FOREIGN KEY (`activity_id`) REFERENCES `activities` (`id`),
  CONSTRAINT `fk_activity_status_logs_operator` FOREIGN KEY (`operator_user_id`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
