-- Dedicated Gibbon write-back account (Phase G4).
-- Only the seven tables the adapter writes are granted, and only SELECT /
-- INSERT / UPDATE: no DELETE, no DDL, no access to the rest of the schema.
CREATE USER IF NOT EXISTS 'msoe_write'@'%' IDENTIFIED BY 'msoe_gibbon_write_2026';
ALTER USER 'msoe_write'@'%' IDENTIFIED BY 'msoe_gibbon_write_2026';

GRANT SELECT, INSERT, UPDATE ON gibbon.gibbonStaffAbsence      TO 'msoe_write'@'%';
GRANT SELECT, INSERT, UPDATE ON gibbon.gibbonStaffAbsenceDate  TO 'msoe_write'@'%';
GRANT SELECT, INSERT, UPDATE ON gibbon.gibbonStaffCoverage     TO 'msoe_write'@'%';
GRANT SELECT, INSERT, UPDATE ON gibbon.gibbonStaffCoverageDate TO 'msoe_write'@'%';
GRANT SELECT, INSERT, UPDATE ON gibbon.gibbonMessenger         TO 'msoe_write'@'%';
GRANT SELECT, INSERT, UPDATE ON gibbon.gibbonMessengerTarget   TO 'msoe_write'@'%';
GRANT SELECT, INSERT, UPDATE ON gibbon.gibbonMessengerReceipt  TO 'msoe_write'@'%';

FLUSH PRIVILEGES;
