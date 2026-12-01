-- What a worker found in force on the connection its lock is on, for how soon the server
-- would notice that connection dead: read by the worker from that connection itself,
-- since no other session can see it (S5-2.8). A target, not a bound: zero means the
-- setting is not in force there (a Unix socket, a platform without it), and a proxy
-- between the two keeps its own counsel.
ALTER TABLE workers ADD COLUMN detection jsonb;
