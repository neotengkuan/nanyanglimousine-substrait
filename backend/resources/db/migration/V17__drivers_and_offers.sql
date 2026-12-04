-- 4 Dec 2026: a driver register with each driver's preferences, and batch job offers.
--
-- drivers       : one row per driver. Preferences are the driver's own answers (they can
--                 update them from the link in every offer), 'ask' / NULL until given.
--                 profile_token is the driver's private link to their profile page.
--                 external_ref is the Dataverse DriverTable row it mirrors, when known.
-- driver_offers : one row per driver per offer. A booking's offers go out in batches by
--                 priority rank. The first driver to accept is assigned, and every other
--                 pending offer for that booking becomes 'withdrawn' (shown as "job already
--                 taken" if opened later).
CREATE TABLE drivers (
    id                    BIGINT        NOT NULL AUTO_INCREMENT,
    name                  VARCHAR(120)  NOT NULL,
    phone                 VARCHAR(40)   NULL,
    email                 VARCHAR(254)  NULL,
    car_plate             VARCHAR(20)   NULL,
    vehicle               VARCHAR(80)   NULL,
    priority_rank         INT           NOT NULL DEFAULT 100,
    active                TINYINT(1)    NOT NULL DEFAULT 1,
    food_policy           VARCHAR(16)   NOT NULL DEFAULT 'ask',
    children_without_seat VARCHAR(16)   NOT NULL DEFAULT 'ask',
    infant_seats          INT           NOT NULL DEFAULT 0,
    child_seats           INT           NOT NULL DEFAULT 0,
    boosters              INT           NOT NULL DEFAULT 0,
    max_large_bags        INT           NULL,
    max_small_bags        INT           NULL,
    helps_with_luggage    TINYINT(1)    NULL,
    smoker                TINYINT(1)    NULL,
    meet_and_greet        TINYINT(1)    NULL,
    profile_token         CHAR(43)      NOT NULL,
    external_ref          VARCHAR(100)  NULL,
    updated_at            DATETIME      NULL,
    updated_by            VARCHAR(20)   NULL,
    PRIMARY KEY (id),
    UNIQUE KEY uq_drivers_phone (phone),
    UNIQUE KEY uq_drivers_profile_token (profile_token),
    KEY ix_drivers_rank (active, priority_rank)
) DEFAULT CHARSET=utf8mb4;

CREATE TABLE driver_offers (
    id            BIGINT       NOT NULL AUTO_INCREMENT,
    booking_id    BIGINT       NOT NULL,
    driver_id     BIGINT       NOT NULL,
    batch_no      INT          NOT NULL,
    token         CHAR(43)     NOT NULL,
    sent_at       DATETIME     NOT NULL,
    response      VARCHAR(16)  NOT NULL DEFAULT 'pending',
    responded_at  DATETIME     NULL,
    email_state   VARCHAR(20)  NULL,
    email_error   VARCHAR(300) NULL,
    whatsapp_at   DATETIME     NULL,
    PRIMARY KEY (id),
    UNIQUE KEY uq_driver_offers_token (token),
    UNIQUE KEY uq_driver_offers_booking_driver (booking_id, driver_id),
    KEY ix_driver_offers_booking (booking_id, response)
) DEFAULT CHARSET=utf8mb4;

ALTER TABLE bookings ADD COLUMN offers_started_at DATETIME NULL;
ALTER TABLE bookings ADD COLUMN offers_stopped_at DATETIME NULL;
ALTER TABLE bookings ADD COLUMN driver_id BIGINT NULL;
