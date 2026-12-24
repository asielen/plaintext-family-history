# A date in another calendar

Read this when a record gives an Old Style date, a feast day, a Hebrew date, a date from an Orthodox register, or an English date from January to March before 1752.

`date:` is always today's (Gregorian) calendar (SPEC §11). A date in another calendar (Old Style, an Orthodox register, a feast day, a Hebrew date) is never converted in your head: run `fha date convert DATE --from julian|hebrew` or `fha date feast NAME YEAR`, put the day it prints in `date:` and its `notes:` line in the claim's notes; `value:` keeps the record's own words.

When it prints a caution or two readings (an English January to March date before 1752 with one year, a feast kept on two days, plain Adar in a leap year), do not pick silently: SPEC §11 says which to take, and when the record does not settle it, ask him. When the caution is the one for a date after 14 September 1752 and the record is Russian, Greek or from an Orthodox church, convert the date and carry on without asking.

`fha date feast` gives no such caution, so an English or Irish feast from 1 January to 24 March before 1752 (Candlemas, Shrove Tuesday) needs the same check, and a date read as the next year gets a `notes:` line saying the record wrote one year.
