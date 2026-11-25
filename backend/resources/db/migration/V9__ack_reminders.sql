-- Acknowledgement reminders, and the driver's email address.
--
-- At T-60 min the check emails whoever still has not acknowledged; at T-15 min it
-- emails the driver about arrival. "Never the same reminder twice" needs a durable mark,
-- so each kind gets one column on the booking:
--
--   reminder_ack_sent_at     the T-60 acknowledgement reminder was dispatched
--   reminder_arrival_sent_at the T-15 arrival reminder was dispatched
--
-- The mark means "dispatched", not "delivered": it is stamped when an email was actually
-- attempted, so a failed send is not retried every five minutes (which would be the
-- blast of duplicate mail the rule exists to prevent). The failure is recorded on the
-- case instead, where staff can see it. A booking with no email address on file keeps
-- its column NULL, so adding the address later still gets the reminder.
--
-- Single-clause statements only, as V2/V4/V8 warn: OceanBase rejects combined ALTERs.

ALTER TABLE bookings ADD COLUMN driver_email VARCHAR(254) NULL;

ALTER TABLE bookings ADD COLUMN reminder_ack_sent_at DATETIME NULL;

ALTER TABLE bookings ADD COLUMN reminder_arrival_sent_at DATETIME NULL;

-- Reminder outcomes, kept apart from notify_state/notify_error, which are the owner's
-- RED-case alert. Both can be set on the same case and they mean different things.

ALTER TABLE cases ADD COLUMN reminder_state VARCHAR(20) NULL;

ALTER TABLE cases ADD COLUMN reminder_error VARCHAR(300) NULL;