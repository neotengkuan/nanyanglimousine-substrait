-- Whether the owner was emailed about a RED case, and why not if it failed.
--
-- The email is a courtesy on top of the queue, never a requirement: the case exists
-- whether or not Gmail answers. These two columns make a silent failure visible on the
-- case row instead of leaving staff to assume the owner saw it.
--
--   NULL       not applicable (not RED, or the feature is off)
--   'sent'     accepted by the SMTP server
--   'skipped'  OWNER_EMAIL or GMAIL_APP_PASSWORD not configured
--   'failed'   a send was attempted and did not work; notify_error says why
--
-- Single-clause statements only, as V2/V4 warn: OceanBase rejects combined ALTERs.

ALTER TABLE cases ADD COLUMN notify_state VARCHAR(20) NULL;

ALTER TABLE cases ADD COLUMN notify_error VARCHAR(300) NULL;