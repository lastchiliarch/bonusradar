"""MySQL schema for Bonusraders.

Five tables describe the card domain and the activity/card relation; everything
else is account, auth or delivery plumbing. There is no card normalization table
any more: a user card always points at a row in `card_products`, and unknown card
names go to `card_requests` for operations to review.
"""

from __future__ import annotations

MYSQL_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS `issuers` (
  `code` VARCHAR(64) NOT NULL,
  `name` VARCHAR(128) NOT NULL,
  `country_code` VARCHAR(8) DEFAULT NULL,
  `is_active` TINYINT NOT NULL DEFAULT 1,
  `created_at` DATETIME(3) NOT NULL,
  `updated_at` DATETIME(3) NOT NULL,
  PRIMARY KEY (`code`),
  KEY `idx_issuers_name` (`name`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `card_products` (
  `code` VARCHAR(64) NOT NULL,
  `display_name` VARCHAR(128) NOT NULL,
  `alias` VARCHAR(64) DEFAULT NULL,
  `issuer_code` VARCHAR(64) NOT NULL,
  `country_code` VARCHAR(8) NOT NULL DEFAULT 'CN',
  `network_code` VARCHAR(32) DEFAULT NULL,
  `level_code` VARCHAR(32) DEFAULT NULL,
  `type_code` VARCHAR(16) DEFAULT NULL,
  `is_active` TINYINT NOT NULL DEFAULT 1,
  `created_at` DATETIME(3) NOT NULL,
  `updated_at` DATETIME(3) NOT NULL,
  PRIMARY KEY (`code`),
  KEY `idx_card_products_issuer` (`issuer_code`, `is_active`),
  KEY `idx_card_products_display` (`display_name`),
  CONSTRAINT `fk_card_products_issuer` FOREIGN KEY (`issuer_code`) REFERENCES `issuers` (`code`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `user_cards` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `user_id` VARCHAR(64) NOT NULL,
  `product_code` VARCHAR(64) NOT NULL,
  `nickname` VARCHAR(64) DEFAULT NULL,
  `issue_region` VARCHAR(12) DEFAULT NULL,
  `created_at` DATETIME(3) NOT NULL,
  `updated_at` DATETIME(3) NOT NULL,
  `deleted_at` DATETIME(3) DEFAULT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uniq_user_cards_holding` (`user_id`, `product_code`, `deleted_at`),
  KEY `idx_user_cards_user` (`user_id`, `deleted_at`),
  KEY `idx_user_cards_product` (`product_code`),
  CONSTRAINT `fk_user_cards_product` FOREIGN KEY (`product_code`) REFERENCES `card_products` (`code`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `card_requests` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `user_id` VARCHAR(64) NOT NULL,
  `input_text` VARCHAR(255) NOT NULL,
  `nickname` VARCHAR(64) DEFAULT NULL,
  `note` TEXT DEFAULT NULL,
  `status` VARCHAR(16) NOT NULL DEFAULT 'pending',
  `reviewed_by` VARCHAR(255) DEFAULT NULL,
  `reviewed_at` DATETIME(3) DEFAULT NULL,
  `created_at` DATETIME(3) NOT NULL,
  PRIMARY KEY (`id`),
  KEY `idx_card_requests_status` (`status`, `created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `activity_index_push_dispatches` (
  `activity_id` BIGINT UNSIGNED NOT NULL,
  `user_id` VARCHAR(64) NOT NULL,
  `email_log_id` BIGINT UNSIGNED DEFAULT NULL,
  `sent_at` DATETIME(3) NOT NULL,
  PRIMARY KEY (`activity_id`, `user_id`),
  KEY `idx_index_push_user` (`user_id`, `sent_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `users` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `user_uid` VARCHAR(64) NOT NULL,
  `username` VARCHAR(64) NOT NULL,
  `password_hash` VARCHAR(255) NOT NULL,
  `email` VARCHAR(255) DEFAULT NULL,
  `email_verified` TINYINT NOT NULL DEFAULT 0,
  `status` SMALLINT NOT NULL,
  `push_email_enabled` TINYINT NOT NULL DEFAULT 0,
  `push_min_value_amount` DECIMAL(12,2) DEFAULT NULL,
  `province_code` VARCHAR(12) DEFAULT NULL,
  `city_code` VARCHAR(12) DEFAULT NULL,
  `pending_email` VARCHAR(255) DEFAULT NULL,
  `pending_email_verified` TINYINT NOT NULL DEFAULT 0,
  `closed_at` DATETIME(3) DEFAULT NULL,
  `deleted_at` DATETIME(3) DEFAULT NULL,
  `created_at` DATETIME(3) NOT NULL,
  `updated_at` DATETIME(3) NOT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uniq_users_user_uid` (`user_uid`),
  UNIQUE KEY `uniq_users_username` (`username`),
  UNIQUE KEY `uniq_users_email` (`email`),
  KEY `idx_users_status` (`status`, `updated_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `account_status_logs` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `user_uid` VARCHAR(64) NOT NULL,
  `from_status` SMALLINT DEFAULT NULL,
  `to_status` SMALLINT NOT NULL,
  `reason_code` VARCHAR(64) NOT NULL,
  `operator_user_id` VARCHAR(64) DEFAULT NULL,
  `created_at` DATETIME(3) NOT NULL,
  PRIMARY KEY (`id`),
  KEY `idx_account_status_logs_user` (`user_uid`, `created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `email_send_logs` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `provider` VARCHAR(32) NOT NULL,
  `scene` VARCHAR(64) NOT NULL,
  `recipient_email` VARCHAR(255) NOT NULL,
  `recipient_email_masked` VARCHAR(255) NOT NULL,
  `subject` VARCHAR(255) DEFAULT NULL,
  `status` VARCHAR(32) NOT NULL,
  `resend_email_id` VARCHAR(128) DEFAULT NULL,
  `error_code` VARCHAR(64) DEFAULT NULL,
  `error_message` TEXT DEFAULT NULL,
  `last_webhook_event` VARCHAR(64) DEFAULT NULL,
  `created_at` DATETIME(3) NOT NULL,
  `updated_at` DATETIME(3) NOT NULL,
  PRIMARY KEY (`id`),
  KEY `idx_email_send_logs_scene` (`scene`, `created_at`),
  KEY `idx_email_send_logs_resend` (`resend_email_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `resend_webhook_events` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `svix_id` VARCHAR(128) NOT NULL,
  `svix_timestamp` VARCHAR(32) NOT NULL,
  `event_type` VARCHAR(64) NOT NULL,
  `resend_email_id` VARCHAR(128) DEFAULT NULL,
  `payload` LONGTEXT NOT NULL,
  `received_at` DATETIME(3) NOT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uniq_resend_webhook_events_svix` (`svix_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `verification_codes` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `email` VARCHAR(255) NOT NULL,
  `scene` VARCHAR(64) NOT NULL,
  `code_hash` CHAR(64) NOT NULL,
  `expires_at` DATETIME(3) NOT NULL,
  `attempt_count` INT NOT NULL DEFAULT 0,
  `consumed_at` DATETIME(3) DEFAULT NULL,
  `last_sent_at` DATETIME(3) NOT NULL,
  `locked_at` DATETIME(3) DEFAULT NULL,
  `created_at` DATETIME(3) NOT NULL,
  `updated_at` DATETIME(3) NOT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uniq_verification_codes_email_scene` (`email`, `scene`),
  KEY `idx_verification_codes_expiry` (`expires_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `auth_sessions` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `session_token_hash` CHAR(64) NOT NULL,
  `user_uid` VARCHAR(64) NOT NULL,
  `session_type` VARCHAR(16) NOT NULL,
  `status` VARCHAR(16) NOT NULL,
  `created_at` DATETIME(3) NOT NULL,
  `expires_at` DATETIME(3) NOT NULL,
  `revoked_at` DATETIME(3) DEFAULT NULL,
  `last_seen_at` DATETIME(3) DEFAULT NULL,
  `ip_address` VARCHAR(64) DEFAULT NULL,
  `user_agent` VARCHAR(512) DEFAULT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uniq_auth_sessions_token` (`session_token_hash`),
  KEY `idx_auth_sessions_user` (`user_uid`, `status`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------------
-- 活动检索模型（唯一活动表；旧 wool_activities / activity_cards 已下线）
--
-- 地区的三个 JSON 列对应三个不同的约束主体，不可互换：
--   issue_regions    = 卡在哪发（约束卡）
--   regions          = 人在哪（约束人）
--   merchant_regions = 店在哪（软约束，命中后只提示）
-- 集合列一律用 ["ALL"] 表示不限，禁止空数组（索引里空数组不产生 term）。
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS `activity` (
  `id` BIGINT UNSIGNED NOT NULL,
  `group_id` VARCHAR(64) NOT NULL,
  `title` VARCHAR(255) NOT NULL,
  `status` TINYINT NOT NULL DEFAULT 1,
  `merchants` JSON NOT NULL,
  `countries` JSON NOT NULL,
  `regions` JSON NOT NULL,
  `issue_regions` JSON NOT NULL,
  `merchant_regions` JSON NOT NULL,
  `banks` JSON NOT NULL,
  `networks` JSON NOT NULL,
  `card_types` JSON NOT NULL,
  `product_ids` JSON NOT NULL,
  `min_level_weight` INT NOT NULL DEFAULT 0,
  `threshold_amount` DECIMAL(12,2) NOT NULL DEFAULT 0,
  `discount_amount` DECIMAL(12,2) NOT NULL DEFAULT 0,
  `discount_max` DECIMAL(12,2) DEFAULT NULL,
  `monthly_value` DECIMAL(12,2) DEFAULT NULL,
  `reward_form` VARCHAR(24) NOT NULL DEFAULT 'discount',
  `frequency` VARCHAR(16) NOT NULL DEFAULT 'once',
  `max_times` INT NOT NULL DEFAULT 1,
  `audience` VARCHAR(16) NOT NULL DEFAULT 'all',
  `scenario` VARCHAR(24) NOT NULL DEFAULT 'OTHER',
  `stack_group` VARCHAR(64) DEFAULT NULL,
  `risk_level` VARCHAR(12) NOT NULL DEFAULT 'LOW',
  `need_location_change` TINYINT NOT NULL DEFAULT 0,
  `quota_status` VARCHAR(12) NOT NULL DEFAULT 'unknown',
  `quota_checked_at` DATETIME(3) DEFAULT NULL,
  `start_time` BIGINT NOT NULL,
  `end_time` BIGINT NOT NULL,
  `raw_json` JSON NOT NULL,
  `created_at` DATETIME(3) NOT NULL,
  `updated_at` DATETIME(3) NOT NULL,
  PRIMARY KEY (`id`),
  KEY `idx_activity_status_time` (`status`, `end_time`),
  KEY `idx_activity_group` (`group_id`),
  KEY `idx_activity_updated` (`updated_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 不合格行落这里，而不是静默丢弃。填充流程先跑 activity_row.validate。
CREATE TABLE IF NOT EXISTS `activity_rejected` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `source_id` VARCHAR(64) DEFAULT NULL,
  `payload` JSON NOT NULL,
  `errors` JSON NOT NULL,
  `created_at` DATETIME(3) NOT NULL,
  PRIMARY KEY (`id`),
  KEY `idx_activity_rejected_source` (`source_id`, `created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
"""


# ---------------------------------------------------------------------------
# 老库升级（ensure_schema() 会按需执行，确保部署新代码时不必手工 ALTER）
# ---------------------------------------------------------------------------

MYSQL_COLUMN_RENAMES: tuple[tuple[str, str, str], ...] = (
    # (table, legacy_column, current_column)
    ("user_cards", "user_label", "nickname"),
    # 老库的 user_cards.card_product 就是现在的 product_code
    ("user_cards", "card_product", "product_code"),
    # 状态流水表早期用数字 user_id，现在是 user_uid
    ("account_status_logs", "user_id", "user_uid"),
)

MYSQL_COLUMN_MIGRATIONS: tuple[tuple[str, str, str], ...] = (
    # (table, column, ddl)
    (
        "card_products",
        "alias",
        "ALTER TABLE `card_products` ADD COLUMN `alias` VARCHAR(64) DEFAULT NULL AFTER `display_name`",
    ),
    (
        "card_products",
        "country_code",
        "ALTER TABLE `card_products` ADD COLUMN `country_code` VARCHAR(8) NOT NULL DEFAULT 'CN' AFTER `issuer_code`",
    ),
    (
        "users",
        "province_code",
        "ALTER TABLE `users` ADD COLUMN `province_code` VARCHAR(12) DEFAULT NULL",
    ),
    (
        "users",
        "city_code",
        "ALTER TABLE `users` ADD COLUMN `city_code` VARCHAR(12) DEFAULT NULL AFTER `province_code`",
    ),
    (
        "activity",
        "scenario",
        "ALTER TABLE `activity` ADD COLUMN `scenario` VARCHAR(24) NOT NULL DEFAULT 'OTHER' AFTER `audience`",
    ),
    (
        "activity",
        "stack_group",
        "ALTER TABLE `activity` ADD COLUMN `stack_group` VARCHAR(64) DEFAULT NULL AFTER `scenario`",
    ),
    (
        "activity",
        "risk_level",
        "ALTER TABLE `activity` ADD COLUMN `risk_level` VARCHAR(12) NOT NULL DEFAULT 'LOW' AFTER `stack_group`",
    ),
    (
        "activity",
        "need_location_change",
        "ALTER TABLE `activity` ADD COLUMN `need_location_change` TINYINT NOT NULL DEFAULT 0 AFTER `risk_level`",
    ),
    (
        "user_cards",
        "nickname",
        "ALTER TABLE `user_cards` ADD COLUMN `nickname` VARCHAR(64) DEFAULT NULL AFTER `product_code`",
    ),
    (
        "user_cards",
        "issue_region",
        "ALTER TABLE `user_cards` ADD COLUMN `issue_region` VARCHAR(12) DEFAULT NULL AFTER `nickname`",
    ),
    (
        "card_requests",
        "nickname",
        "ALTER TABLE `card_requests` ADD COLUMN `nickname` VARCHAR(64) DEFAULT NULL AFTER `input_text`",
    ),
)

MYSQL_COLUMN_DROPS: tuple[tuple[str, str], ...] = (
    # (table, column) —— 已废弃的字段
    ("user_cards", "is_primary"),
    ("user_cards", "opened_at"),
    # 老 user_cards 的卡归一化流水（card_code 还是 NOT NULL，不删掉插卡会直接报错）
    ("user_cards", "card_code"),
    ("user_cards", "activity_type"),
    ("user_cards", "raw_data"),
    ("user_cards", "normalization_status"),
    ("user_cards", "normalization_confidence"),
    ("user_cards", "normalization_version"),
    ("user_cards", "normalized_at"),
    ("user_cards", "alias"),
    ("user_cards", "is_deleted"),
    # 投稿/审核功能已移除：提交权限字段不再使用
    ("users", "activity_submission_permission"),
)

#: 老库里是 NOT NULL、但现在允许留空的列（注册不再强制邮箱）
MYSQL_COLUMN_NULLABLE: tuple[tuple[str, str, str], ...] = (
    ("users", "email", "ALTER TABLE `users` MODIFY COLUMN `email` VARCHAR(255) DEFAULT NULL"),
    (
        "users",
        "password_hash",
        "ALTER TABLE `users` MODIFY COLUMN `password_hash` VARCHAR(255) DEFAULT NULL",
    ),
)

MYSQL_TABLE_DROPS: tuple[str, ...] = (
    # 领奖提醒功能已整体移除，残留的去重表一并清掉
    "activity_claim_dispatches",
    "activity_index_claim_dispatches",
    # 旧表推送已下线，去重表不再使用
    "activity_push_dispatches",
    # 投稿/审核流程已移除，状态流水表不再使用
    "wool_activity_status_logs",
    # 旧活动表 / 挂卡表 / 文件资产表整体下线
    "activity_cards",
    "wool_activities",
    "file_assets",
    # 2026-05 那版 demo 的残留（老召回键、老匹配结果、老目录候选、魔法链接凭据）
    "user_activity_matches",
    "user_entity_recall_keys",
    "activity_recall_keys",
    "card_catalog_candidates",
    "dictionary_items",
    "auth_challenges",
    "admin_users",
)
