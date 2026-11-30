import './styles/App.css'
import Ask from './components/Ask'
import Header from './components/Header'
import Footer from './components/Footer'
import Home from './components/Home'
import Leagues from './components/Leagues'
import LeagueDetail from './components/LeagueDetail'
import Teams from './components/Teams'
import TeamDetail from './components/TeamDetail'
import RegisterTeam from './components/RegisterTeam'
import Schedule from './components/Schedule'
import ScoreEntry from './components/ScoreEntry'
import Reports from './components/Reports'
import IncidentReports from './components/IncidentReports'
import AdminUsers from './components/AdminUsers'
import AdminSetup from './components/AdminSetup'
import SignIn from './components/SignIn'
import SignUp from './components/SignUp'
import Profile from './components/Profile'
import CreateGame from './components/CreateGame'
import NotFound from './components/NotFound'
import { BrowserRouter, Route, Routes } from 'react-router-dom'
import AuthProvider from './AuthProvider'

function App() {
  return (
    <AuthProvider>
      <BrowserRouter>
        <div className="app-shell">
          <Header />
          <Routes>
            <Route path="/" element={<Home />} />
            <Route path="/leagues" element={<Leagues />} />
            <Route path="/leagues/:leagueId" element={<LeagueDetail />} />
            <Route path="/teams" element={<Teams />} />
            <Route path="/teams/new" element={<RegisterTeam />} />
            <Route path="/teams/:teamId" element={<TeamDetail />} />
            <Route path="/schedule" element={<Schedule />} />
            <Route path="/games/:gameId/score" element={<ScoreEntry />} />
            <Route path="/reports" element={<Reports />} />
            <Route path="/ask" element={<Ask />} />
            <Route path="/incidents" element={<IncidentReports />} />
            <Route path="/admin/users" element={<AdminUsers />} />
            <Route path="/admin/setup" element={<AdminSetup />} />
            <Route path="/sign-in" element={<SignIn />} />
            <Route path="/sign-up" element={<SignUp />} />
            <Route path="/profile" element={<Profile />} />
            <Route path="/admin/games/new" element={<CreateGame />} />
            <Route path="*" element={<NotFound />} />
          </Routes>
          <Footer />
        </div>
      </BrowserRouter>
    </AuthProvider>
  )
}

export default App
