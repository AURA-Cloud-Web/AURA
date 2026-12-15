"use client"

import { useState } from "react"
import { CalendarDays, ChevronRight, Loader2 } from "lucide-react"
import { useCohortProfile } from "@/hooks/use-cohort-profile"
import { useElectives } from "@/hooks/use-electives"

interface TimetableSetupCardProps {
  onComplete: () => void
  availableLabGroups?: string[]
}

type Step = "year" | "section" | "lab_group" | "electives" | "saving"

/** First-time setup wizard shown when a student has no cohort configured. */
export function TimetableSetupCard({ onComplete, availableLabGroups }: TimetableSetupCardProps) {
  const { options, loading: cohortLoading, saving, saveCohort, error: cohortError } = useCohortProfile()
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
  const [electiveChoices, setElectiveChoices] = useState<string[] | null>(null)
  const [error, setError] = useState<string | null>(null)

  const programOption = options.find((option) => option.program === selectedProgram) ?? options[0]
  const yearOptions = programOption?.years ?? []
  const activeYearOption = yearOptions.find((option) => option.year === selectedYear)
  const availableSections = activeYearOption?.sections.length ? activeYearOption.sections : ["ALL"]
  const labGroupOptions =
    availableLabGroups && availableLabGroups.length > 0
      ? availableLabGroups
      : ["G1", "G2", "G3", "G4", "G5", "G6", "G7", "G8"]
  const electives = electivesData?.electives ?? []
  const selectedElectives = electiveChoices ?? electives.filter((elective) => elective.selected).map((elective) => elective.course_code)

  const handleLabGroupNext = async (labGroup = selectedLabGroup) => {
    if (!programOption || !selectedYear || !selectedSection || !selectedSem) return
    setStep("saving")
    setError(null)
    setSelectedLabGroup(labGroup)
    try {
      await saveCohort({
        program: programOption.program,
        branch: selectedBranch ?? programOption.branches[0],
        year: selectedYear,
        semester: selectedSem,
        section: selectedSection,
        lab_group: labGroup,
      })
      if (selectedYear >= 3 || ["MTech", "MSc", "PhD"].includes(programOption.program)) {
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
    <div className="rounded-2xl border border-theme-yellow/30 bg-theme-gray p-5">
      <div className="mb-4 flex items-center gap-2">
        <CalendarDays className="size-4 shrink-0 text-theme-yellow" />
        <h2 className="text-sm font-semibold text-neutral-200">
          Set Up Your Timetable
        </h2>
      </div>

      <p className="mb-5 text-xs leading-relaxed text-neutral-400">
        AURA needs your year and section to show your personalised class schedule.
        This only takes a few seconds.
      </p>

      {(error || cohortError) && (
        <p className="mb-4 rounded-lg border border-theme-red/30 bg-theme-red/10 px-3 py-2 text-xs text-red-400">
          {error || cohortError}
        </p>
      )}

      {/* ── Step: Year ─────────────────────────────────────────── */}
      {step === "year" && (
        <div>
          <p className="mb-3 text-xs font-medium text-neutral-300">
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
                    setSelectedSection(null)
                  }}
                  className={`rounded-lg border px-2.5 py-1 text-[11px] font-medium transition-colors ${
                    (programOption?.program ?? selectedProgram) === opt.program
                      ? "border-theme-yellow bg-theme-yellow/10 text-theme-yellow"
                      : "border-theme-gray-light bg-theme-gray-light/40 text-neutral-400"
                  }`}
                >
                  {opt.program}
                </button>
              ))}
            </div>
          )}
          {programOption && programOption.branches.length > 1 && (
            <label className="mb-3 flex items-center gap-2 text-xs text-neutral-300">
              Branch
              <select
                value={selectedBranch ?? programOption.branches[0]}
                onChange={(event) => setSelectedBranch(event.target.value)}
                className="rounded-lg border border-theme-gray-light bg-theme-gray px-2 py-1"
              >
                {programOption.branches.map((branch) => <option key={branch}>{branch}</option>)}
              </select>
            </label>
          )}
          {yearOptions.length === 0 && (
            <p className="text-xs text-neutral-400">{cohortLoading ? "Loading cohort options…" : "Cohort options are unavailable."}</p>
          )}
          <div className="grid grid-cols-2 gap-2">
            {yearOptions.map((opt) => (
              <button
                key={opt.year}
                type="button"
                onClick={() => {
                  setSelectedYear(opt.year)
                  setSelectedSem(opt.semesters[0] ?? null)
                  setSelectedSection(null)
                }}
                className={`rounded-xl border px-3 py-2.5 text-left text-xs font-medium transition-colors ${
                  selectedYear === opt.year
                    ? "border-theme-yellow bg-theme-yellow/10 text-theme-yellow"
                    : "border-theme-gray-light bg-theme-gray-light/40 text-neutral-300 hover:border-theme-gray-lighter"
                }`}
              >
                Year {opt.year}
              </button>
            ))}
          </div>
          {activeYearOption && activeYearOption.semesters.length > 1 && (
            <label className="mt-3 flex items-center gap-2 text-xs text-neutral-300">
              Semester
              <select
                value={selectedSem ?? ""}
                onChange={(event) => { setSelectedSem(Number(event.target.value)); setSelectedSection(null) }}
                className="rounded-lg border border-theme-gray-light bg-theme-gray px-2 py-1"
              >
                {activeYearOption.semesters.map((semester) => <option key={semester}>{semester}</option>)}
              </select>
            </label>
          )}
          <button
            type="button"
            onClick={() => setStep("section")}
            disabled={!selectedYear || !selectedSem}
            className="mt-4 flex w-full items-center justify-center gap-1.5 rounded-xl bg-gradient-to-r from-theme-red to-theme-yellow py-2.5 text-xs font-bold text-black transition-opacity hover:opacity-90 disabled:opacity-40"
          >
            Next <ChevronRight className="size-3.5" />
          </button>
        </div>
      )}

      {/* ── Step: Section ──────────────────────────────────────── */}
      {step === "section" && (
        <div>
          <p className="mb-3 text-xs font-medium text-neutral-300">
            Step 2 of 4 — Which section are you in?
          </p>
          <div className="grid grid-cols-4 gap-2">
            {availableSections.map((sec) => (
              <button
                key={sec}
                type="button"
                onClick={() => setSelectedSection(sec)}
                className={`rounded-xl border px-3 py-3 text-center text-sm font-bold transition-colors ${
                  selectedSection === sec
                    ? "border-theme-yellow bg-theme-yellow/10 text-theme-yellow"
                    : "border-theme-gray-light bg-theme-gray-light/40 text-neutral-300 hover:border-theme-gray-lighter"
                }`}
              >
                {sec === "ALL" ? "Common" : sec}
              </button>
            ))}
          </div>
          <button
            type="button"
            onClick={() => setStep("lab_group")}
            disabled={!selectedSection}
            className="mt-4 flex w-full items-center justify-center gap-1.5 rounded-xl bg-gradient-to-r from-theme-red to-theme-yellow py-2.5 text-xs font-bold text-black transition-opacity hover:opacity-90 disabled:opacity-40"
          >
            Next <ChevronRight className="size-3.5" />
          </button>
          <button
            type="button"
            onClick={() => setStep("year")}
            className="mt-2 w-full text-center text-[10px] text-neutral-500 underline underline-offset-2"
          >
            ← Back
          </button>
        </div>
      )}

      {/* ── Step: Lab Group ──────────────────────────────────────── */}
      {step === "lab_group" && (
        <div>
          <p className="mb-3 text-xs font-medium text-neutral-300">
            Step 3 of 4 — Which lab group are you in?
          </p>
          <div className="grid grid-cols-4 gap-2">
            {labGroupOptions.map((grp) => (
              <button
                key={grp}
                type="button"
                onClick={() => setSelectedLabGroup(grp)}
                className={`rounded-xl border px-3 py-3 text-center text-sm font-bold transition-colors ${
                  selectedLabGroup === grp
                    ? "border-theme-yellow bg-theme-yellow/10 text-theme-yellow"
                    : "border-theme-gray-light bg-theme-gray-light/40 text-neutral-300 hover:border-theme-gray-lighter"
                }`}
              >
                {grp}
              </button>
            ))}
          </div>
          <button
            type="button"
            onClick={() => void handleLabGroupNext()}
            disabled={!selectedLabGroup}
            className="mt-4 flex w-full items-center justify-center gap-1.5 rounded-xl bg-gradient-to-r from-theme-red to-theme-yellow py-2.5 text-xs font-bold text-black transition-opacity hover:opacity-90 disabled:opacity-40"
          >
            Next <ChevronRight className="size-3.5" />
          </button>
          <button
            type="button"
            onClick={() => setStep("section")}
            className="mt-2 w-full text-center text-[10px] text-neutral-500 underline underline-offset-2"
          >
            ← Back
          </button>
          <button
             type="button"
             onClick={() => void handleLabGroupNext(null)}
             className="mt-2 w-full text-center text-[10px] text-neutral-500 underline underline-offset-2"
          >
             I don&apos;t have a lab group
          </button>
        </div>
      )}

      {/* ── Step: Electives ────────────────────────────────────── */}
      {step === "electives" && (
        <div>
          <p className="mb-3 text-xs font-medium text-neutral-300">
            Step 4 of 4 — Select your elective courses (optional)
          </p>
          {electivesLoading ? (
            <div className="flex items-center gap-2 text-xs text-neutral-500">
              <Loader2 className="size-3.5 animate-spin" /> Loading electives…
            </div>
          ) : electivesError ? (
            <button type="button" onClick={() => void refetchElectives()} className="text-xs text-neutral-300 underline">
              Could not load electives. Retry
            </button>
          ) : electives.length === 0 ? (
            <p className="text-xs text-neutral-500">No electives found for your cohort.</p>
          ) : (
            <div className="max-h-52 space-y-1.5 overflow-y-auto pr-1">
              {electives.map((elective) => (
                <button
                  key={elective.course_code}
                  type="button"
                  onClick={() => toggleElective(elective.course_code)}
                  aria-pressed={selectedElectives.includes(elective.course_code)}
                  className={`flex w-full items-center gap-2.5 rounded-xl border px-3 py-2.5 text-left text-xs transition-colors ${
                    selectedElectives.includes(elective.course_code)
                      ? "border-theme-yellow bg-theme-yellow/10"
                      : "border-theme-gray-light bg-theme-gray-light/40 hover:border-theme-gray-lighter"
                  }`}
                >
                  <span
                    className={`inline-flex size-4 shrink-0 items-center justify-center rounded border text-[10px] font-bold ${
                      selectedElectives.includes(elective.course_code)
                        ? "border-theme-yellow bg-theme-yellow text-black"
                        : "border-theme-gray-lighter text-neutral-500"
                    }`}
                  >
                    {selectedElectives.includes(elective.course_code) ? "✓" : ""}
                  </span>
                  <span>
                    <span className="block font-medium text-neutral-200">
                      {elective.course_name}
                    </span>
                    <span className="text-[10px] text-neutral-500">{elective.course_code}</span>
                  </span>
                </button>
              ))}
            </div>
          )}
          <button
            type="button"
            onClick={() => void handleSaveElectives()}
            disabled={electivesLoading || Boolean(electivesError)}
            className="mt-4 flex w-full items-center justify-center gap-1.5 rounded-xl bg-gradient-to-r from-theme-red to-theme-yellow py-2.5 text-xs font-bold text-black transition-opacity hover:opacity-90"
          >
            Save &amp; Show My Timetable
          </button>
          <button
            type="button"
            onClick={onComplete}
            className="mt-2 w-full text-center text-[10px] text-neutral-500 underline underline-offset-2"
          >
            Skip electives for now
          </button>
        </div>
      )}

      {/* ── Saving ─────────────────────────────────────────────── */}
      {(step === "saving" || saving) && (
        <div className="flex items-center justify-center gap-2 py-4 text-xs text-neutral-400">
          <Loader2 className="size-4 animate-spin text-theme-yellow" />
          Setting up your timetable…
        </div>
      )}
    </div>
  )
}
