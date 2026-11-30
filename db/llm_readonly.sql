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

-- What the app already serves without a login: leagues, teams, rosters, schedule, scores
GRANT SELECT ON Sport, League, LeagueView, Team, RosterMembership, Facility, Game
    TO hokierec_llm_public, hokierec_llm_full;
GRANT SELECT (user_id, first_name, last_name) ON Users TO hokierec_llm_public, hokierec_llm_full;
GRANT SELECT (game_id, home_score, away_score, forfeit_team_id) ON LatestScoreReport TO hokierec_llm_public;

-- Administrators also see score history, officiating, incidents and membership history
GRANT SELECT ON LatestScoreReport, ScoreReport, OfficiatingAssignment, IncidentReport, MembershipPeriod
    TO hokierec_llm_full;
GRANT SELECT (role, is_active) ON Users TO hokierec_llm_full;
