# Lumen Lamps: on-call guide for the web shop
(Fictional sample document.)

The on-call engineer acknowledges an alert within 10 minutes. If nobody responds in 20 minutes, the pager calls the engineering manager, Dev Malhotra.

When checkout fails, first switch payments to the backup provider with the feature flag `payments_backup`, then investigate. Do not restart the database during business hours.

After every outage longer than 15 minutes, write a short review within 3 working days. Reviews describe causes, not people to blame.

Shifts last one week and change hands on Monday at 10:00.
