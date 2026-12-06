-- 6 Dec 2026: customers can message us from their booking page. Each message is a case, and
-- the triage crew drafts a reply for staff to check and send.
--
-- cases.draft_reply : the crew's approved draft, or NULL (no draft yet, or none made).
-- cases.draft_state : 'pending' | 'ready' | 'staff' (the crew left it to staff) | 'failed'.
-- cases.draft_note  : why there is no draft (a short reason), for the Cases page.
ALTER TABLE cases ADD COLUMN draft_reply TEXT NULL;
ALTER TABLE cases ADD COLUMN draft_state VARCHAR(20) NULL;
ALTER TABLE cases ADD COLUMN draft_note VARCHAR(300) NULL;
