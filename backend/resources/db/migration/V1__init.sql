-- Nanyang Limousine — initial schema (OceanBase / MySQL dialect).
-- All DDL lives here; the application never creates tables.

CREATE TABLE bookings (
    id                  BIGINT        NOT NULL AUTO_INCREMENT,
    reference           VARCHAR(12)   NOT NULL,
    customer_name       VARCHAR(120)  NOT NULL,
    customer_email      VARCHAR(254)  NOT NULL,
    customer_phone      VARCHAR(40)   NOT NULL,
    vehicle_code        VARCHAR(32)   NOT NULL,
    hours               DECIMAL(4,1)  NOT NULL,
    pickup_at           DATETIME      NOT NULL,
    pickup_location     VARCHAR(255)  NOT NULL,
    dropoff_location    VARCHAR(255)  NULL,
    passengers          INT           NOT NULL DEFAULT 1,
    luggage             INT           NOT NULL DEFAULT 0,
    airport_pickup      TINYINT(1)    NOT NULL DEFAULT 0,
    notes               VARCHAR(1000) NULL,
    status              VARCHAR(20)   NOT NULL DEFAULT 'pending',
    quoted_total_cents  INT           NOT NULL,
    currency            CHAR(3)       NOT NULL DEFAULT 'SGD',
    driver_name         VARCHAR(120)  NULL,
    admin_notes         VARCHAR(2000) NULL,
    created_at          DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at          DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uq_bookings_reference (reference),
    KEY ix_bookings_status_pickup (status, pickup_at),
    KEY ix_bookings_pickup (pickup_at)
) DEFAULT CHARSET=utf8mb4;