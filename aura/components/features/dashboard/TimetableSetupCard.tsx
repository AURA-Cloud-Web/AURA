"use client"

import { useState } from "react"
import { CalendarDays, ChevronRight, Loader2, Search } from "lucide-react"
import { useCohortProfile, type CohortProfile, type CohortProgramOption } from "@/hooks/use-cohort-profile"
import { useElectives } from "@/hooks/use-electives"

interface TimetableSetupCardProps {
  onComplete: () => void
  availableLabGroups?: string[]
}

type Step = "year" | "section" | "lab_group" | "electives" | "saving"

const compact = (text: string) => text.toLowerCase().replace(/[^a-z0-9]/g, "")

/** The saved programme and branch, as the form lists them. */
function savedProgramme(key: string | null | undefined, options: CohortProgramOption[]): { program?: string; branch?: string } {
  if (!key) return {}
  for (const { program, branch_keys } of options) {
    const branch = Object.entries(branch_keys ?? {}).find(([, saved]) => saved === key)?.[0]
    if (branch) return { program, branch }
  }
  const option = options.find(({ program }) => compact(key).startsWith(compact(program)))
  return { program: option?.program }
}

/** What the student saved last time, without anything that is no longer offered. */
function savedChoices(profile: CohortProfile | null, options: CohortProgramOption[]) {
  const programme = savedProgramme(profile?.cohort_key, options)
  const option = options.find(({ program }) => program === (programme.program ?? "BTech")) ?? options[0]
  const year = option?.years.find((offered) => offered.year === profile?.current_year)
  const semester = year?.semesters.find((offered) => offered === profile?.current_sem) ?? year?.semesters[0]
  const sections = year?.sections.length ? year.sections : ["ALL"]
  const groups = profile?.current_lab_group?.split("/") ?? []
  return {
    ...programme,
    year: year?.year ?? null,
    semester: semester ?? null,
    section: (year && sections.find((offered) => offered === profile?.current_sec)) ?? null,
    labGroup: groups.filter((group) => !/^T\d+$/.test(group)).join("/") || null,
    tutorial: groups.find((group) => /^T\d+$/.test(group)) ?? null,
  }
}

/** Asks for the cohort and electives, starting from what the student saved before. */
export function TimetableSetupCard({ onComplete, availableLabGroups }: TimetableSetupCardProps) {
  const {
    profile, options, optionsFailed, reloadOptions, loading: cohortLoading, saving, saveCohort, error: cohortError,
  } = useCohortProfile()
  const [step, setStep] = useState<Step>("year")
  const [cohortSaved, setCohortSaved] = useState(false)
  const {
    data: electivesData,
    loading: electivesLoading,
    error: electivesError,
    refetch: refetchElectives,
    saveSelections,
  } = useElectives({ enabled: cohortSaved })
  const [selectedProgram, setSelectedProgram] = useState("BTech")
  const [selectedBranch, setSelectedBranch] = useState<string>()
  const [selectedYear, setSelectedYear] = useState<number | null>(null)
  const [selectedSem, setSelectedSem] = useState<number | null>(null)
  const [selectedSection, setSelectedSection] = useState<string | null>(null)
  const [selectedLabGroup, setSelectedLabGroup] = useState<string | null>(null)
  const [tutorial, setTutorial] = useState<string | null>(null)
  const [electiveChoices, setElectiveChoices] = useState<string[] | null>(null)
  const [electiveSearch, setElectiveSearch] = useState("")
  const [error, setError] = useState<string | null>(null)

  // Fill in the saved choices once, unless the student was quicker.
  const [filled, setFilled] = useState(false)
  if (!filled && !cohortLoading && options.length > 0) {
    setFilled(true)
    if (selectedYear === null && selectedBranch === undefined) {
      const saved = savedChoices(profile, options)
      if (saved.program) setSelectedProgram(saved.program)
      setSelectedBranch(saved.branch)
      setSelectedYear(saved.year)
      setSelectedSem(saved.semester)
      setSelectedSection(saved.section)
      setSelectedLabGroup(saved.labGroup)
      setTutorial(saved.tutorial)
    }
  }

  const programOption = options.find((option) => option.program === selectedProgram) ?? options[0]
  const yearOptions = programOption?.years ?? []
  const activeYearOption = yearOptions.find((option) => option.year === selectedYear)
  const availableSections = activeYearOption?.sections.length ? activeYearOption.sections : ["ALL"]
  const branch = selectedBranch ?? programOption?.branches[0] ?? ""
  const groups = activeYearOption?.groups
  const groupOptions = groups
    ? [...new Set([...(groups[""] ?? []), ...(groups[branch] ?? [])])]
    : availableLabGroups?.length ? availableLabGroups : ["G1", "G2", "G3", "G4", "G5", "G6", "G7", "G8"]
  const labGroupOptions = groupOptions.filter((group) => !/^T\d+$/.test(group))
  const tutorialOptions = groupOptions.filter((group) => /^T\d+$/.test(group))
  // A group of another year or branch does not count as chosen.
  const chosenLabGroup = labGroupOptions.find((group) => group === selectedLabGroup) ?? null
  const chosenTutorial = tutorialOptions.find((group) => group === tutorial) ?? null
  const electives = electivesData?.electives ?? []
  const selectedElectives = electiveChoices ?? electives.filter((elective) => elective.selected).map((elective) => elective.course_code)
  const searched = compact(electiveSearch)
  const listedElectives = electives.filter(({ course_name, course_code }) =>
    compact(course_name).includes(searched) || compact(course_code).includes(searched))

  const chooseSection = (section: string | null) => {
    if (section === selectedSection) return
    setSelectedSection(section)
    // Groups belong to a section.
    setSelectedLabGroup(null)
    setTutorial(null)
  }

  const handleLabGroupNext = async (labGroup = chosenLabGroup, tutorialGroup = chosenTutorial) => {
    if (!programOption || !selectedYear || !selectedSection || !selectedSem) return
    setStep("saving")
    setError(null)
    try {
      await saveCohort({
        program: programOption.program,
        branch: selectedBranch ?? programOption.branches[0],
        year: selectedYear,
        semester: selectedSem,
        section: selectedSection,
        lab_group: [labGroup, tutorialGroup].filter(Boolean).join("/") || null,
      })
      const offersElectives = activeYearOption?.elective_branches?.some((b) => !b || b === branch)
      if (selectedYear >= 3 || offersElectives || ["MTech", "MSc", "PhD"].includes(programOption.program)) {
        setCohortSaved(true)
        setStep("electives")
      } else {
        onComplete()
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save. Please try again.")
      setStep("lab_group")
    }
  }

  const handleSaveElectives = async () => {
    setStep("saving")
    setError(null)
    try {
      if (electives.length > 0) await saveSelections(selectedElectives)
      onComplete()
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save. Please try again.")
      setStep("electives")
    }
  }

  const toggleElective = (code: string) => {
    setElectiveChoices(selectedElectives.includes(code)
      ? selectedElectives.filter((choice) => choice !== code)
      : [...selectedElectives, code])
  }

  return (
    <div className="rounded-2xl border border-blue-200 bg-card p-5">
      <div className="mb-4 flex items-center gap-2">
        <CalendarDays className="size-4 shrink-0 text-aura-cobalt" />
        <h2 className="text-sm font-semibold text-aura-navy-soft">
          Set Up Your Timetable
        </h2>
      </div>

      <p className="mb-5 text-xs leading-relaxed text-aura-slate">
        {profile?.is_configured
          ? "Your saved choices are filled in. Change only what is different."
          : "AURA needs your year and section to show your personalised class schedule. This only takes a few seconds."}
      </p>

      {(error || cohortError) && (
        <p className="mb-4 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-destructive">
          {error || cohortError}
        </p>
      )}

      {/* ── Step: Year ─────────────────────────────────────────── */}
      {step === "year" && (
        <div>
          <p className="mb-3 text-xs font-medium text-aura-navy-soft">
            Step 1 of 4 — Which year are you in?
          </p>
          {options.length > 1 && (
            <div className="mb-3 flex flex-wrap gap-1.5">
              {options.map((opt) => (
                <button
                  key={opt.program}
                  type="button"
                  onClick={() => {
                    setSelectedProgram(opt.program)
                    setSelectedBranch(undefined)
                    setSelectedYear(null)
                    setSelectedSem(null)
                    chooseSection(null)
                  }}
                  className={`rounded-lg border px-2.5 py-1 text-[11px] font-medium transition-colors ${
                    (programOption?.program ?? selectedProgram) === opt.program
                      ? "border-aura-cobalt bg-accent text-aura-cobalt"
                      : "border-border bg-muted text-aura-slate"
                  }`}
                >
                  {opt.program}
                </button>
              ))}
            </div>
          )}
          {programOption && programOption.branches.length > 1 && (
            <label className="mb-3 flex items-center gap-2 text-xs text-aura-navy-soft">
              Branch
              <select
                value={selectedBranch ?? programOption.branches[0]}
                onChange={(event) => setSelectedBranch(event.target.value)}
                className="rounded-lg border border-border bg-card px-2 py-1"
              >
                {programOption.branches.map((branch) => <option key={branch}>{branch}</option>)}
              </select>
            </label>
          )}
          {yearOptions.length === 0 && (
            <p role="status" className="text-xs text-aura-slate">
              {cohortLoading ? "Loading cohort options…" : optionsFailed ? (
                <>
                    Could not load the years and sections.{" "}
                    <button type="button" onClick={() => void reloadOptions()} className="font-semibold text-aura-cobalt underline">
                      Try again
                    </button>
                </>
              ) : "Cohort options are unavailable."}
            </p>
          )}
          <div className="grid grid-cols-2 gap-2">
            {yearOptions.map((opt) => (
              <button
                key={opt.year}
                type="button"
                onClick={() => {
                  if (opt.year === selectedYear) return
                  setSelectedYear(opt.year)
                  setSelectedSem(opt.semesters[0] ?? null)
                  chooseSection(null)
                }}
                aria-pressed={selectedYear === opt.year}
                className={`rounded-xl border px-3 py-2.5 text-left text-xs font-medium transition-colors ${
                  selectedYear === opt.year
                    ? "border-aura-cobalt bg-accent text-aura-cobalt"
                    : "border-border bg-muted text-aura-navy-soft hover:border-aura-border-strong"
                }`}
              >
                Year {opt.year}
              </button>
            ))}
          </div>
          {activeYearOption && activeYearOption.semesters.length > 1 && (
            <label className="mt-3 flex items-center gap-2 text-xs text-aura-navy-soft">
              Semester
              <select
                value={selectedSem ?? ""}
                onChange={(event) => { setSelectedSem(Number(event.target.value)); chooseSection(null) }}
                className="rounded-lg border border-border bg-card px-2 py-1"
              >
                {activeYearOption.semesters.map((semester) => <option key={semester}>{semester}</option>)}
              </select>
            </label>
          )}
          <button
            type="button"
            onClick={() => setStep("section")}
            disabled={!selectedYear || !selectedSem}
            className="mt-4 flex w-full items-center justify-center gap-1.5 rounded-xl bg-primary py-2.5 text-xs font-bold text-primary-foreground hover:bg-action-hover transition-opacity hover:opacity-90 disabled:opacity-40"
          >
            Next <ChevronRight className="size-3.5" />
          </button>
        </div>
      )}

      {/* ── Step: Section ──────────────────────────────────────── */}
      {step === "section" && (
        <div>
          <p className="mb-3 text-xs font-medium text-aura-navy-soft">
            Step 2 of 4 — Which section are you in?
          </p>
          <div className="grid grid-cols-4 gap-2">
            {availableSections.map((sec) => (
              <button
                key={sec}
                type="button"
                onClick={() => chooseSection(sec)}
                aria-pressed={selectedSection === sec}
                className={`rounded-xl border px-3 py-3 text-center text-sm font-bold transition-colors ${
                  selectedSection === sec
                    ? "border-aura-cobalt bg-accent text-aura-cobalt"
                    : "border-border bg-muted text-aura-navy-soft hover:border-aura-border-strong"
                }`}
              >
                {sec === "ALL" ? "Common" : sec}
              </button>
            ))}
          </div>
          <button
            type="button"
            onClick={() => {
              if (groupOptions.length) setStep("lab_group")
              else void handleLabGroupNext(null, null)
            }}
            disabled={!selectedSection}
            className="mt-4 flex w-full items-center justify-center gap-1.5 rounded-xl bg-primary py-2.5 text-xs font-bold text-primary-foreground hover:bg-action-hover transition-opacity hover:opacity-90 disabled:opacity-40"
          >
            Next <ChevronRight className="size-3.5" />
          </button>
          <button
            type="button"
            onClick={() => setStep("year")}
            className="mt-2 w-full text-center text-[10px] text-aura-slate underline underline-offset-2"
          >
            ← Back
          </button>
        </div>
      )}

      {/* ── Step: Lab Group ──────────────────────────────────────── */}
      {step === "lab_group" && (
        <div>
          <p className="mb-3 text-xs font-medium text-aura-navy-soft">
            Step 3 of 4 — {labGroupOptions.length ? "Which lab group are you in?" : "Choose your group"}
          </p>
          <div className="grid grid-cols-4 gap-2">
            {labGroupOptions.map((grp) => (
              <button
                key={grp}
                type="button"
                onClick={() => setSelectedLabGroup(grp)}
                aria-pressed={chosenLabGroup === grp}
                className={`rounded-xl border px-3 py-3 text-center text-sm font-bold transition-colors ${
                  chosenLabGroup === grp
                    ? "border-aura-cobalt bg-accent text-aura-cobalt"
                    : "border-border bg-muted text-aura-navy-soft hover:border-aura-border-strong"
                }`}
              >
                {grp}
              </button>
            ))}
          </div>
          {tutorialOptions.length > 0 && (
            <label className="mt-3 flex items-center gap-2 text-xs text-aura-navy-soft">
              Tutorial group
              <select
                className="rounded-lg border border-border bg-card px-2 py-1"
                value={chosenTutorial ?? ""}
                onChange={(event) => setTutorial(event.target.value || null)}
              >
                <option value="">No tutorial group</option>
                {tutorialOptions.map((group) => <option key={group}>{group}</option>)}
              </select>
            </label>
          )}
          <button
            type="button"
            onClick={() => void handleLabGroupNext()}
            disabled={!chosenLabGroup && !chosenTutorial}
            className="mt-4 flex w-full items-center justify-center gap-1.5 rounded-xl bg-primary py-2.5 text-xs font-bold text-primary-foreground hover:bg-action-hover transition-opacity hover:opacity-90 disabled:opacity-40"
          >
            Next <ChevronRight className="size-3.5" />
          </button>
          <button
            type="button"
            onClick={() => setStep("section")}
            className="mt-2 w-full text-center text-[10px] text-aura-slate underline underline-offset-2"
          >
            ← Back
          </button>
          <button
             type="button"
             onClick={() => void handleLabGroupNext(null)}
             className="mt-2 w-full text-center text-[10px] text-aura-slate underline underline-offset-2"
          >
             I don&apos;t have a lab group
          </button>
        </div>
      )}

      {/* ── Step: Electives ────────────────────────────────────── */}
      {step === "electives" && (
        <div>
          <p className="mb-3 text-xs font-medium text-aura-navy-soft">
            Step 4 of 4 — Select your elective courses (optional)
          </p>
          {electivesLoading ? (
            <div className="flex items-center gap-2 text-xs text-aura-slate">
              <Loader2 className="size-3.5 animate-spin" /> Loading electives…
            </div>
          ) : electivesError ? (
            <button type="button" onClick={() => void refetchElectives()} className="text-xs text-aura-navy-soft underline">
              Could not load electives. Retry
            </button>
          ) : electives.length === 0 ? (
            <p className="text-xs text-aura-slate">No electives found for your cohort.</p>
          ) : (
            <>
            <div className="relative mb-2">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-quiet" />
              <input
                type="search"
                autoComplete="off"
                value={electiveSearch}
                onChange={(event) => setElectiveSearch(event.target.value)}
                placeholder="Search by course name or code…"
                aria-label="Search electives"
                className="h-10 w-full rounded-lg border border-border bg-card pl-8 pr-2.5 text-xs text-aura-navy-soft outline-none transition-colors placeholder:text-aura-slate focus:border-aura-cobalt focus:ring-2 focus:ring-blue-500/15"
              />
            </div>
            {/* The search can hide a chosen course, so the choices are always named here. */}
            <p role="status" className="mb-2 text-[11px] text-aura-slate">
              {selectedElectives.length ? `Selected: ${selectedElectives.join(", ")}` : "Nothing selected yet"}
              {listedElectives.length === 0 && ` · No elective matches “${electiveSearch.trim()}”`}
            </p>
            <div className="max-h-52 space-y-1.5 overflow-y-auto pr-1">
              {listedElectives.map((elective) => (
                <button
                  key={elective.course_code}
                  type="button"
                  onClick={() => toggleElective(elective.course_code)}
                  aria-pressed={selectedElectives.includes(elective.course_code)}
                  className={`flex w-full items-center gap-2.5 rounded-xl border px-3 py-2.5 text-left text-xs transition-colors ${
                    selectedElectives.includes(elective.course_code)
                      ? "border-aura-cobalt bg-accent"
                      : "border-border bg-muted hover:border-aura-border-strong"
                  }`}
                >
                  <span
                    className={`inline-flex size-4 shrink-0 items-center justify-center rounded border text-[10px] font-bold ${
                      selectedElectives.includes(elective.course_code)
                        ? "border-aura-cobalt bg-primary text-primary-foreground hover:bg-action-hover"
                        : "border-aura-border-strong text-aura-slate"
                    }`}
                  >
                    {selectedElectives.includes(elective.course_code) ? "✓" : ""}
                  </span>
                  <span>
                    <span className="block font-medium text-aura-navy-soft">
                      {elective.course_name}
                    </span>
                    <span className="text-[10px] text-aura-slate">{elective.course_code}</span>
                  </span>
                </button>
              ))}
            </div>
            </>
          )}
          <button
            type="button"
            onClick={() => void handleSaveElectives()}
            disabled={electivesLoading || Boolean(electivesError)}
            className="mt-4 flex w-full items-center justify-center gap-1.5 rounded-xl bg-primary py-2.5 text-xs font-bold text-primary-foreground hover:bg-action-hover transition-opacity hover:opacity-90"
          >
            Save &amp; Show My Timetable
          </button>
          <button
            type="button"
            onClick={onComplete}
            className="mt-2 w-full text-center text-[10px] text-aura-slate underline underline-offset-2"
          >
            Skip electives for now
          </button>
        </div>
      )}

      {/* ── Saving ─────────────────────────────────────────────── */}
      {(step === "saving" || saving) && (
        <div className="flex items-center justify-center gap-2 py-4 text-xs text-aura-slate">
          <Loader2 className="size-4 animate-spin text-aura-cobalt" />
          Setting up your timetable…
        </div>
      )}
    </div>
  )
}
