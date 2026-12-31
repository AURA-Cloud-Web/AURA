/**
 * Structured data carried on the "calendar-action" SSE event. Two variants
 * share the channel, discriminated by `type`:
 *   - "booking" (default): a booking/reminder was created — Backend M3 (Dhruvam)
 *     owns that tool logic; rendered as a confirmation card.
 *   - "connect_required": the student asked for a calendar action but hasn't
 *     linked Google Calendar — rendered as an inline "Connect Google Calendar"
 *     CTA (the GPT/Claude connector pattern). Set by the orchestrator when a
 *     calendar tool returns calendar_not_connected.
 *   - "timetable_sync": a background timetable sync was accepted — rendered
 *     as a progress card while the frontend polls the app's calendar facade.
 *   - "timetable_sync_confirmation": a preview is ready for explicit user
 *     confirmation before any calendar events are written.
 *   - "confirmation_required": the backend is asking the student to confirm a
 *     calendar write (sync preview or unsync). Rendered as inline Confirm /
 *     Cancel buttons; Confirm sends "confirm" through the normal chat path so
 *     the backend confirmation gate is unchanged.
 */
export interface CalendarPlanDecision {
  taskId?: string
  planRevision?: number
  planHash?: string
  decision: "confirm" | "cancel" | "modify" | "alternatives" | "approve" | "reject" | "reschedule"
  note?: string
  slotIndex?: number
  goalId?: string
  goalRevision?: number
  bookingId?: string
  bookingRevision?: number
  startAt?: string
  endAt?: string
  reason?: string
}

export type CalendarStatusPhase =
  | "planning"
  | "retrieving_context"
  | "checking_conflicts"
  | "checking_availability"
  | "finding_common_slots"
  | "plan_ready"
  | "waiting_for_clarification"
  | "waiting_for_confirmation"
  | "booking_proposed"
  | "booking_confirmed"
  | "booking_rescheduled"
  | "booking_cancelled"
  | "executing"
  | "verifying"
  | "completed"
  | "partially_completed"
  | "failed"
  | "cancelled"
  | "goal_created"
  | "evaluating"
  | "recommendation_ready"
  | "replanning"
  | "partial_failure"
  | "goal_progress_updated"
  | "approval_required"
  | "action_completed"
  | "verification_completed"
  | "warning"

export type CalendarPlanPhase =
  | "plan_ready"
  | "waiting_for_clarification"
  | "waiting_for_confirmation"
  | "approval_required"
  | "executing"
  | "verifying"
  | "completed"
  | "partially_completed"
  | "partial_failure"
  | "failed"
  | "cancelled"

export type GoalStatus =
  | "ACTIVE"
  | "PAUSED"
  | "COMPLETED"
  | "EXPIRED"
  | "CANCELLED"
  | "BLOCKED"

export type AutomationLevel = 0 | 1 | 2 | 3

export interface GoalProgressSummary {
  completed_minutes: number
  scheduled_minutes: number
  target_minutes: number
  remaining_minutes: number
  status: GoalStatus | string
}

export interface PlanExplanation {
  summary: string
  reason_codes: string[]
  matched_constraints: string[]
  unmet_constraints: string[]
  affected_existing_events: string[]
}

export interface GoalRecommendation {
  finding_type: string
  severity: "info" | "warning" | "critical" | string
  title: string
  description: string
  affected_dates?: string[]
  suggested_action?: string | null
}

export interface CalendarPlanItem {
  action_id: string
  action_type: string
  title: string
  date: string
  start_time: string
  end_time: string
  duration_minutes: number
  calendar_id?: string
  conflict_status: string
  reason?: string
  status?: string
  verified?: boolean
  html_link?: string
  error?: string
  booking_id?: string | null
  location?: string | null
  meeting_link?: string | null
  attendees?: string[] | null
}

export interface CalendarPlanAlternative {
  slot_index: number
  date: string
  start_time: string
  end_time: string
  duration_minutes: number
  reason?: string
  score?: number
  label?: string | null
  available_count?: number | null
  total_count?: number | null
  required_available?: boolean | null
  rank_reasons?: string[] | null
  completeness?: string | null
  start_at?: string | null
  end_at?: string | null
}

export interface CalendarPlanClarification {
  missing_fields: string[]
  prompt: string
}

export interface CalendarPlanVerificationSummary {
  verified_count: number
  total_count: number
  notes: string[]
  complete: boolean
}

export type BookingStatus =
  | "proposed"
  | "pending_confirmation"
  | "confirming"
  | "confirmed"
  | "rescheduled"
  | "cancelled"
  | "completed"
  | "failed"
  | "expired"

export type BookingType = "faculty_appointment" | "group_meeting" | "office_hours" | "advising"

export type ParticipantRole = "organizer" | "host" | "required" | "optional"

export type ParticipantRSVP = "pending" | "accepted" | "declined" | "tentative" | "cancelled"

export interface BookingParticipantSummary {
  erp_id?: string | null
  participant_erp_id?: string | null
  name?: string | null
  display_name?: string | null
  full_name?: string | null
  email?: string | null
  participant_email?: string | null
  role?: string | null
  required?: boolean | null
  rsvp_status?: string | null
  availability_state?: string | null
}

export interface AvailabilitySummary {
  total_participants?: number | null
  available_count?: number | null
  required_available?: boolean | null
  completeness?: string | null
  status_label?: string | null
  privacy_note?: string | null
}

export interface CalendarActionData {
  type?:
    | "booking"
    | "booking_confirmation"
    | "appointment_booking"
    | "group_meeting"
    | "connect_required"
    | "timetable_sync"
    | "timetable_sync_confirmation"
    | "confirmation_required"
    | "calendar_plan"
  event_title?: string
  date?: string
  time?: string
  attendees?: string[]
  status?:
    | BookingStatus
    | "pending"
    | Uppercase<BookingStatus | "pending">
    | string
  calendar_link?: string
  description?: string
  // connect_required variant
  provider?: string
  connect_path?: string
  reason?: string
  message?: string
  event_count?: number
  // confirmation_required variant: which calendar write awaits the go-ahead.
  action?:
    | "sync_timetable"
    | "unsync_timetable"
    | "edit_timetable"
    | "confirm_booking"
    | "reschedule_booking"
    | "cancel_booking"
    | "create_group_meeting"
  // calendar_plan variant (Phase 2)
  task_id?: string
  plan_revision?: number
  plan_hash?: string | null
  phase?: CalendarPlanPhase
  objective?: string
  plan_items?: CalendarPlanItem[]
  affected_count?: number
  alternatives?: CalendarPlanAlternative[]
  clarification?: CalendarPlanClarification
  verification_summary?: CalendarPlanVerificationSummary
  warnings?: string[]
  // Phase 3 autonomous goal & explanation extensions
  goal_id?: string | null
  goal_revision?: number | null
  automation_level?: AutomationLevel | number | null
  goal_progress?: GoalProgressSummary | null
  explanation?: PlanExplanation | null
  recommendations?: GoalRecommendation[] | null
  // Phase 4 booking & multi-user coordination extensions
  booking_id?: string | null
  booking_status?: BookingStatus | string | null
  booking_revision?: number | null
  booking_type?: BookingType | string | null
  faculty_name?: string | null
  host_erp_id?: string | null
  participants?: BookingParticipantSummary[] | null
  location?: string | null
  meeting_link?: string | null
  duration_minutes?: number | null
  availability_summary?: AvailabilitySummary | null
  completeness?: string | null
}

export interface PreferredTimeWindow {
  start_time: string
  end_time: string
  label?: string | null
}

export interface BlockedTimeWindow {
  day?: string | null
  date?: string | null
  start_time: string
  end_time: string
  reason?: string | null
}

export interface PreferenceOverrideSuggestion {
  field: string
  current_value?: unknown
  suggested_value: unknown
  observation_count: number
  message?: string | null
}

export interface SchedulingPreferences {
  preferred_days: string[]
  preferred_windows: PreferredTimeWindow[]
  morning_evening_bias: "morning" | "afternoon" | "evening" | "neutral"
  min_break_minutes: number
  max_daily_study_minutes: number
  preferred_session_minutes: number
  max_sessions_per_day: number
  avoid_late_night: boolean
  late_night_cutoff_hour: number
  lecture_buffer_minutes: number
  exam_priority_weight: number
  blocked_windows: BlockedTimeWindow[]
  learned_overrides?: PreferenceOverrideSuggestion[] | null
  automation_level?: AutomationLevel
  automation_disabled?: boolean
  updated_at?: string | null
}

export interface AutomationPolicy {
  automation_level: AutomationLevel
  automation_disabled: boolean
  advanced_automation_allowed?: boolean
  updated_at?: string | null
}

export interface GoalRevision {
  id?: number
  goal_id: string
  revision: number
  trigger_type: string
  status: string
  reason_summary?: string | null
  decision_metadata?: PlanExplanation | null
  plan_snapshot?: {
    objective?: string
    plan_items?: CalendarPlanItem[]
    warnings?: string[]
  } | null
  approval_status: "pending" | "approved" | "rejected" | "auto_applied" | string
  approved_at?: string | null
  created_at?: string | null
}

export interface GoalEventRef {
  event_id?: string
  title?: string
  date?: string
  start_time?: string
  end_time?: string
  status?: string
  html_link?: string | null
}

export interface SchedulingGoal {
  goal_id: string
  title: string
  description?: string | null
  goal_type?: string | null
  subject?: string | null
  start_date?: string | null
  deadline_at?: string | null
  target_minutes: number
  target_sessions?: number | null
  completed_minutes: number
  scheduled_minutes: number
  remaining_minutes?: number
  priority: number
  constraints?: Record<string, unknown> | null
  constraints_json?: Record<string, unknown> | null
  automation_level: AutomationLevel
  status: GoalStatus
  active_task_id?: string | null
  current_revision: number
  event_refs?: GoalEventRef[]
  decision_metadata?: PlanExplanation | null
  last_evaluated_at?: string | null
  next_evaluation_at?: string | null
  last_replan_at?: string | null
  replan_count?: number
  expires_at?: string | null
  created_at?: string | null
  updated_at?: string | null
  pending_revision?: GoalRevision | null
}

export interface GoalNotification {
  notification_id: string
  goal_id?: string | null
  kind: string
  severity: "info" | "warning" | "critical" | "error" | "success" | string
  title: string
  body: string
  payload?: Record<string, unknown> | null
  read_at?: string | null
  created_at?: string | null
}

export interface GoalActionHistoryItem {
  id?: string | number
  goal_id?: string | null
  action_type: string
  actor?: string | null
  status: string
  summary?: string | null
  error?: string | null
  created_at?: string | null
  metadata?: Record<string, unknown> | null
}

export interface GoalDashboardData {
  goals: SchedulingGoal[]
  pending_approvals: GoalRevision[]
  recommendations: GoalRecommendation[]
  notifications: GoalNotification[]
  action_history: GoalActionHistoryItem[]
  automation_policy?: AutomationPolicy | null
}

export interface ChatMessage {
  role: "user" | "assistant"
  content: string
  timestamp?: number
  answer_provider?: import("./answer-provider").AnswerProvider
  is_personal_data?: boolean
  /** Failed exchanges stay visible but are excluded from model context. */
  error_code?: string
  /** Optional direct action surfaced when a key/provider limit is actionable. */
  error_action?: "add_api_key" | "sign_in"
  /** Distinguishes token-limit failures from key/quota exhaustions. */
  limit_type?: "token_limit" | "key_limit" | "auth_rejected"
  is_error?: boolean
  /** Set when the backend emits a calendar-action SSE event for this turn. */
  calendar_action?: CalendarActionData
  /** The card button behind this question, so that "Try again" presses it again. Never stored. */
  calendar_decision?: CalendarPlanDecision
  /** Sources returned by the backend for this turn (assistant messages only). Persisted per-message so citations survive thread switches and reloads. */
  citations?: Citation[]
}

export interface Citation {
  file: string
  title?: string
  visibility?: string
  authorization?: string[]
  /** Relative path to the raw markdown source (e.g. "infrastructure/foo.md"), used to open the citation side-drawer. Absent for citations that are external URLs only. */
  path?: string
  startLine?: number
  endLine?: number
}

export interface ChatThread {
  id: string
  title: string
  /** Epoch ms of the most recent message; used to group threads by recency in the sidebar. */
  updatedAt?: number
  /** Rolling conversation memory: a digest of the turns older than `summaryTurnCount`, maintained by the backend (pipeline.memory) and persisted here so a long chat keeps its context. */
  summary?: string
  /** Count of leading messages already folded into `summary`. The client sends only `messages.slice(summaryTurnCount)` (plus `summary`) to the backend. */
  summaryTurnCount?: number
  /** Set when this thread was auto-created as the continuation of another on hard context overflow; drives the "Continued from previous conversation" divider. */
  continuedFromId?: string
}

export interface StudentProfile {
  name: string
  program: string
  year: string
  interests: string
}

export interface DirectoryParticipant {
  erp_id: string
  full_name: string
  email?: string | null
  role: "student" | "faculty" | "admin" | string
  department?: string | null
  faculty_initials?: string | null
  courses?: string[]
}

export type AvailabilityRuleType = "recurring_office_hours" | "one_time_available" | "unavailable"

export interface FacultyAvailabilityRule {
  rule_id: string
  faculty_erp_id?: string
  rule_type: AvailabilityRuleType
  day_of_week?: number | null
  day?: string | null
  date?: string | null
  start_time: string
  end_time: string
  slot_duration_minutes?: number
  buffer_minutes?: number
  location?: string | null
  meeting_link?: string | null
  label?: string | null
  is_active?: boolean
}

export interface BookingPolicy {
  policy_id?: string | null
  scope?: string | null
  department?: string | null
  faculty_erp_id?: string | null
  min_notice_minutes: number
  max_horizon_days: number
  min_duration_minutes: number
  max_duration_minutes: number
  default_duration_minutes: number
  buffer_minutes: number
  cancellation_deadline_minutes: number
  auto_confirm_office_hours: boolean
  working_hours_start: string
  working_hours_end: string
  allowed_booking_types?: string[]
  updated_at?: string | null
}

export interface BookingParticipantRecord {
  erp_id: string
  full_name?: string | null
  email?: string | null
  role?: string | null
  participant_role?: ParticipantRole | string
  required?: boolean
  rsvp_status?: ParticipantRSVP | string
  availability_state?: "free" | "busy" | "tentative" | "unknown" | string
}

export interface AppointmentRecord {
  booking_id: string
  booking_type: BookingType | string
  title: string
  description?: string | null
  status: BookingStatus | string
  revision: number
  organizer_erp_id: string
  organizer_name?: string | null
  host_erp_id?: string | null
  host_name?: string | null
  faculty_name?: string | null
  start_at: string
  end_at: string
  date?: string
  start_time?: string
  end_time?: string
  duration_minutes: number
  timezone?: string
  location?: string | null
  meeting_link?: string | null
  calendar_link?: string | null
  completeness?: string | null
  warnings?: string[]
  participants: BookingParticipantRecord[]
  created_at?: string | null
  updated_at?: string | null
  /** What the viewer can do with this booking. */
  actions?: string[]
}

export interface BookingAuditEntry {
  id?: string | number
  audit_id?: string | number
  booking_id: string
  actor_erp_id: string
  actor_role?: string | null
  action: string
  from_status?: string | null
  to_status?: string | null
  reason?: string | null
  metadata?: Record<string, unknown> | null
  created_at?: string | null
}

export interface FacultyAvailabilitySlot {
  date: string
  start_time: string
  end_time: string
  start_at: string
  end_at: string
  duration_minutes: number
  source?: string | null
  location?: string | null
  meeting_link?: string | null
  availability_state?: "free" | "busy" | "tentative" | string
  conflict_status?: string | null
}

export interface FacultyAvailabilityResponse {
  faculty?: DirectoryParticipant | null
  slots: FacultyAvailabilitySlot[]
  completeness: "complete" | "partial" | "calendar_unlinked" | "unavailable" | string
  warnings: string[]
  policy?: BookingPolicy | null
  office_hours_configured?: boolean
}

export interface GroupSlotCandidate {
  slot_index: number
  date: string
  start_time: string
  end_time: string
  start_at: string
  end_at: string
  duration_minutes: number
  score: number
  available_count: number
  total_count: number
  required_available: boolean
  completeness: string
  rank_reasons: string[]
  participant_availability?: Array<{
    erp_id: string
    name?: string | null
    display_name?: string | null
    required?: boolean
    availability_state?: "free" | "busy" | "tentative" | "unknown" | string
    state?: "free" | "busy" | "tentative" | "unknown" | string
  }>
}

export type SharedEventVisibility = "university" | "department" | "cohort" | "invite_only"

export type SharedEventRSVPStatus = "going" | "interested" | "declined"

export interface SharedEventRecord {
  event_id: string
  title: string
  description?: string | null
  category: string
  visibility: SharedEventVisibility | string
  department?: string | null
  organizer_erp_id?: string | null
  organizer_name?: string | null
  start_at: string
  end_at: string
  date?: string
  start_time?: string
  end_time?: string
  location?: string | null
  meeting_link?: string | null
  status?: "scheduled" | "cancelled" | string
  participant_count?: number
  max_participants?: number | null
  my_rsvp?: SharedEventRSVPStatus | null
  has_conflict?: boolean
  conflict_summary?: string | null
  can_edit?: boolean
}

export interface UnifiedNotificationRecord {
  notification_id: string
  source?: "booking" | "goal" | "shared_event" | string
  booking_id?: string | null
  goal_id?: string | null
  event_id?: string | null
  shared_event_id?: string | null
  kind: string
  severity: "info" | "warning" | "critical" | "error" | "success" | string
  title: string
  body: string
  action_url?: string | null
  delivery_status?: string | null
  payload?: Record<string, unknown> | null
  read_at?: string | null
  created_at?: string | null
}
