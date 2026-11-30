-- Read-only grants for the Ask (text-to-SQL) feature. The roles themselves are created by
-- backend/migrate.py (their password comes from .env). Rerunnable; applies to the current schema.
-- Never granted: UserCredentials, AuthSession, AuthLoginAttempt, Users.email/phone/vt_pid/suspended_until.
DO $$
DECLARE r TEXT;
BEGIN
    FOREACH r IN ARRAY ARRAY['hokierec_llm_public', 'hokierec_llm_full'] LOOP
        EXECUTE format('REVOKE ALL ON ALL TABLES IN SCHEMA %I FROM %I', current_schema(), r);
        EXECUTE format('GRANT USAGE ON SCHEMA %I TO %I', current_schema(), r);
    END LOOP;
END $$;

-- Names the app already shows without a login: roster members (any status) and team captains
CREATE OR REPLACE VIEW PublicPlayer AS
SELECT u.user_id, u.first_name, u.last_name FROM Users u
WHERE EXISTS (SELECT 1 FROM RosterMembership r WHERE r.user_id = u.user_id)
   OR EXISTS (SELECT 1 FROM Team t WHERE t.captain_id = u.user_id);

-- What the app already serves without a login: leagues, teams, rosters, schedule, scores
GRANT SELECT ON Sport, League, LeagueView, Team, Facility, Game TO hokierec_llm_public, hokierec_llm_full;
GRANT SELECT ON PublicPlayer TO hokierec_llm_public;
-- The public team page shows each roster entry's status but not invite, join or leave dates
GRANT SELECT (membership_id, team_id, user_id, status) ON RosterMembership TO hokierec_llm_public;
GRANT SELECT (game_id, home_score, away_score, forfeit_team_id) ON LatestScoreReport TO hokierec_llm_public;

-- Administrators also see score history, officiating, incidents and membership history
GRANT SELECT ON RosterMembership, LatestScoreReport, ScoreReport, OfficiatingAssignment, IncidentReport, MembershipPeriod
    TO hokierec_llm_full;
GRANT SELECT (user_id, first_name, last_name, role, is_active) ON Users TO hokierec_llm_full;
