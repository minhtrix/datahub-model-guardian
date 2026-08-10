-- Ticket DATA-4471: remove legacy contact columns from customers.
--
-- The email column predates the notifications service and is believed unused.
ALTER TABLE customers DROP COLUMN email;
