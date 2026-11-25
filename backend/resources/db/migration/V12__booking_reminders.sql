-- Reminders as their own record, because a reminder now happens before its case.
--
-- The acknowledgement request goes out at T-60, but the case does not open until T-45, and
-- the arrival request goes at T-15 while its case opens at pickup. The old design wrote
-- the send outcome straight onto the case, which no longer works: there is no case to
-- write to when the mail goes. This table is the record that always exists.
--
-- One row per booking and kind is also the "never the same reminder twice" guarantee: the
-- INSERT that claims the row is driven by this primary key, so two overlapping runs cannot
-- both send. The affected-row count says which caller won.
--
-- `state`/`error` mirror what the case shows staff ("sent" / "failed" / "skipped"), and
-- are copied onto the case when it opens.
--
-- Supersedes the two `reminder_*_sent_at` columns added in V9. Those are left in place
-- rather than dropped: this deploy has data that predates the table, and a one-way column
-- drop is not worth the risk for two unused fields. Nothing reads them now.

CREATE TABLE booking_reminders (
    booking_id  BIGINT       NOT NULL,
    kind        VARCHAR(16)  NOT NULL,
    sent_at     DATETIME     NULL,
    state       VARCHAR(20)  NULL,
    error       VARCHAR(300) NULL,
    PRIMARY KEY (booking_id, kind),
    KEY ix_booking_reminders_sent (sent_at)
) DEFAULT CHARSET=utf8mb4;