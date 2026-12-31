-- Which settings a layer of booking rules chose itself. It takes the others from
-- the wider layers. NULL marks a row saved before this column existed: what differs
-- from the built-in value there counts as chosen.
ALTER TABLE gcal_booking_policies ADD COLUMN IF NOT EXISTS set_fields JSONB;
