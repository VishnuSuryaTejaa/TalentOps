import React, { useEffect } from 'react';
import { AuthProvider, useAuth, ROLE_HOME } from './lib/auth';
import { navigate, usePath, match } from './lib/router';
import AppShell from './layout/AppShell';
import Login from './pages/Login';
import InterviewRoom from './components/InterviewRoom';
import InterviewMonitor from './components/InterviewMonitor';
import { Loading } from './components/ui';

import RecruiterOverview from './pages/recruiter/RecruiterOverview';
import CandidatesPage from './pages/recruiter/CandidatesPage';
import InterviewsPage from './pages/recruiter/InterviewsPage';
import ManagerOverview from './pages/manager/ManagerOverview';
import ReviewListPage from './pages/manager/ReviewListPage';
import ReviewPage from './pages/manager/ReviewPage';
import FairnessPage from './pages/manager/FairnessPage';
import AdminOverview from './pages/admin/AdminOverview';
import UsersPage from './pages/admin/UsersPage';
import AuditPage from './pages/admin/AuditPage';
import EvaluatorPage from './pages/admin/EvaluatorPage';
import TasksPage from './pages/staff/TasksPage';
import PracticePage from './pages/staff/PracticePage';
import ReplayPage from './pages/staff/ReplayPage';
import JobsPage from './pages/recruiter/JobsPage';
import JobDetailPage from './pages/recruiter/JobDetailPage';
import ApplicationPage from './pages/recruiter/ApplicationPage';
import JobBoardsPage from './pages/recruiter/JobBoardsPage';
import HiringRequestsPage from './pages/manager/HiringRequestsPage';
import JobKitPage from './pages/manager/JobKitPage';
import { CareersPage, JobPostPage } from './pages/careers/CareersPages';
import { ContactPage, PublicThreadPage } from './pages/careers/ContactPages';
import { MessagesInbox, FeedbackInbox, MyFeedback } from './pages/staff/InboxPage';
import { getToken } from './lib/api';

// Route table: [pattern, component, roles allowed (admin always allowed)]
const ROUTES = [
  ['/recruiter', RecruiterOverview, ['recruiter']],
  ['/recruiter/jobs', JobsPage, ['recruiter']],
  ['/recruiter/jobs/:jobId', JobDetailPage, ['recruiter']],
  ['/recruiter/applications/:appId', ApplicationPage, ['recruiter']],
  ['/recruiter/job-boards', JobBoardsPage, ['recruiter']],
  ['/recruiter/candidates', CandidatesPage, ['recruiter']],
  ['/recruiter/interviews', InterviewsPage, ['recruiter']],
  ['/recruiter/tasks', TasksPage, ['recruiter']],
  ['/recruiter/messages', MessagesInbox, ['recruiter']],
  ['/recruiter/messages/:threadId', MessagesInbox, ['recruiter']],
  ['/manager', ManagerOverview, ['hiring_manager']],
  ['/manager/requests', HiringRequestsPage, ['hiring_manager']],
  ['/manager/jobs/:jobId/kit', JobKitPage, ['hiring_manager']],
  ['/manager/interviews', ReviewListPage, ['hiring_manager']],
  ['/manager/review/:roomId', ReviewPage, ['hiring_manager']],
  ['/manager/fairness', FairnessPage, ['hiring_manager']],
  ['/manager/tasks', TasksPage, ['hiring_manager']],
  ['/admin', AdminOverview, []],
  ['/admin/users', UsersPage, []],
  ['/admin/audit', AuditPage, []],
  ['/admin/evaluator', EvaluatorPage, []],
  ['/admin/feedback', FeedbackInbox, []],
  ['/admin/feedback/:threadId', FeedbackInbox, []],
  ['/feedback', MyFeedback, ['recruiter', 'hiring_manager']],
  ['/feedback/:threadId', MyFeedback, ['recruiter', 'hiring_manager']],
];

function Redirect({ to }) {
  useEffect(() => { navigate(to, { replace: true }); }, [to]);
  return null;
}

function StaffApp({ path }) {
  const { user, loading } = useAuth();
  if (loading) return <Loading label="Signing you in…" />;

  if (path === '/login') return user ? <Redirect to={ROLE_HOME[user.role]} /> : <Login />;
  if (!user && (path === '/' || path === '')) return <Redirect to="/careers" />;
  if (!user) return <Redirect to={`/login${path && path !== '/' ? `?next=${encodeURIComponent(path)}` : ''}`} />;

  const practiceReplay = match('/practice/:pid/replay', path);
  if (practiceReplay) return <ReplayPage kind="practice" id={practiceReplay.pid} />;
  const interviewReplay = match('/manager/review/:roomId/replay', path);
  if (interviewReplay) return <ReplayPage kind="interview" id={interviewReplay.roomId} />;
  const practice = match('/practice/:pid', path);
  if (practice) return <PracticePage pid={practice.pid} />;      // full screen, like the candidate's workspace

  for (const [pattern, Page, roles] of ROUTES) {
    const params = match(pattern, path);
    if (!params) continue;
    if (user.role !== 'admin' && !roles.includes(user.role)) return <Redirect to={ROLE_HOME[user.role]} />;
    return <AppShell path={path}><Page {...params} /></AppShell>;
  }
  return <Redirect to={ROLE_HOME[user.role]} />;
}

export default function App() {
  const path = usePath();
  const room = match('/interview/:roomId', path);
  if (room) {
    // Signed-in staff observe and guide the interviewer; everyone else is the candidate (no sign-in).
    // "?as=candidate" lets staff try the candidate experience in the same browser.
    const asCandidate = new URLSearchParams(window.location.search).get('as') === 'candidate';
    return getToken() && !asCandidate ? <InterviewMonitor roomId={room.roomId} /> : <InterviewRoom roomId={room.roomId} />;
  }
  if (path === '/careers' || path === '/careers/') return <CareersPage />;
  const post = match('/careers/:slug', path);
  if (post) return <JobPostPage slug={post.slug} />;
  // Writing to the hiring team: no sign-in (the private link is the key; app/api/routes/messages.py)
  if (path === '/contact' || path === '/contact/') return <ContactPage />;
  const conversation = match('/messages/:token', path);
  if (conversation) return <PublicThreadPage token={conversation.token} />;
  if ((path === '/' || path === '') && !getToken()) return <Redirect to="/careers" />;
  return (
    <AuthProvider>
      <StaffApp path={path} />
    </AuthProvider>
  );
}
