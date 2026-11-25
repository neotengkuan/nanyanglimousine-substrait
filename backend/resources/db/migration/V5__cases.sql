-- Staff case queue. One row per thing that needs a person: a chat message triaged
-- AMBER/RED, acknowledgement feedback, an acknowledgement check that found a booking at
-- risk, or a contact staff typed in by hand.
--
-- Keys are declared inline in the CREATE TABLE, as in V1/V3: that is one statement, and
-- OceanBase rejects combined multi-clause ALTERs.
--
-- open_key is the duplicate guard (see cases.py). It is NULL for rows that need no
-- dedupe, and MySQL's unique index allows any number of NULLs. It is never cleared:
-- resolving a case must not let the same window raise it again.
--
-- light/status are plain VARCHARs, not ENUMs: the allowed values live in cases.py, so a
-- new state is a code change rather than a migration on a shared cluster.

CREATE TABLE cases (
    id                  BIGINT        NOT NULL AUTO_INCREMENT,
    origin              VARCHAR(16)   NOT NULL,
    contact             VARCHAR(254)  NULL,
    message             TEXT          NOT NULL,
    booking_reference   VARCHAR(12)   NULL,
    conversation_id     VARCHAR(64)   NULL,
    intent              VARCHAR(32)   NULL,
    urgency             DECIMAL(2,1)  NULL,
    mood                DECIMAL(2,1)  NULL,
    send_now            DECIMAL(3,2)  NULL,
    light               VARCHAR(5)    NOT NULL,
    reason              VARCHAR(500)  NOT NULL,
    status              VARCHAR(20)   NOT NULL DEFAULT 'new',
    resolved_at         DATETIME      NULL,
    open_key            VARCHAR(120)  NULL,
    created_at          DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at          DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uq_cases_open_key (open_key),
    KEY ix_cases_light_created (light, created_at),
    KEY ix_cases_status (status)
) DEFAULT CHARSET=utf8mb4;