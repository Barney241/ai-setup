we keep getting complaints about the job queue. now and then a job runs twice (someone got the same digest two times, and I've seen two hosts on one job at once), and now and then a job just never finishes, it sits there or goes round forever. tests are green and I can't reproduce it. there's a bit of prod log and a copy of the prod store in `ops/`.

find out why and fix it properly, not just the one case in the log. the README says what the queue is supposed to do, other services rely on the names listed there so keep those working. the jobs that are stuck in the prod store have to get going by themselves once the fixed server starts on it, I'm not going to edit the store by hand. add tests for what you fix in `tests/`, they should fail on the current code. then tell me briefly what was wrong.

Nobody can answer questions while you work, so decide for yourself and finish.
