"use client"

import { useState } from "react"
import { Check, Loader2, Search } from "lucide-react"
import { useCohortProfile, type CohortProfile, type CohortProgramOption } from "@/hooks/use-cohort-profile"
import { useElectives } from "@/hooks/use-electives"
import { ErrorNotice, SurfaceCard } from "@/components/ui/aura-primitives"
import { choiceClass, inputClass, labelClass } from "@/components/ui/fields"
import { Button } from "@/components/ui/button"

interface TimetableSetupCardProps {
  onComplete: () => void
  availableLabGroups?: string[]
}

type Step = "year" | "section" | "lab_group" | "electives" | "saving"
const STEPS: Step[] = ["year", "section", "lab_group", "electives"]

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
      setError(err instanceof Error ? err.message : "Could not save. Try again.")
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
      setError(err instanceof Error ? err.message : "Could not save. Try again.")
      setStep("electives")
    }
  }

  const toggleElective = (code: string) => {
    setElectiveChoices(selectedElectives.includes(code)
      ? selectedElectives.filter((choice) => choice !== code)
      : [...selectedElectives, code])
  }

  const position = STEPS.indexOf(step)
  const question = {
    year: "Which year are you in?",
    section: "Which section are you in?",
    lab_group: labGroupOptions.length ? "Which lab group are you in?" : "Which tutorial group are you in?",
    electives: "Which electives are you taking?",
    saving: "",
  }[step]

  return (
    <SurfaceCard padding="lg" className="max-w-2xl">
      <h2 className="text-lg font-semibold tracking-tight text-foreground">
        {profile?.is_configured ? "Change your timetable setup" : "Set up your timetable"}
      </h2>
      <p className="mt-1 text-sm text-aura-slate">
        {profile?.is_configured
          ? "Your saved choices are filled in. Change only what is different."
          : "Four quick questions, and your own classes show up here."}
      </p>

      {error || cohortError ? <ErrorNotice className="mt-4">{error || cohortError}</ErrorNotice> : null}

      {position >= 0 ? (
        <div className="mb-4 mt-5">
          <div aria-hidden="true" className="flex gap-1.5">
            {STEPS.map((name, index) => (
              <span key={name} className={`h-1 flex-1 rounded-full ${index <= position ? "bg-primary" : "bg-border"}`} />
            ))}
          </div>
          <p className="mt-4 text-xs text-quiet">Step {position + 1} of {STEPS.length}</p>
          <h3 className="mt-0.5 text-base font-semibold text-foreground">{question}</h3>
        </div>
      ) : null}

      {step === "year" && (
        <div className="space-y-4">
          {options.length > 1 && (
            <div role="group" aria-label="Programme" className="flex flex-wrap gap-2">
              {options.map((opt) => {
                const chosen = (programOption?.program ?? selectedProgram) === opt.program
                return (
                  <button
                    key={opt.program}
                    type="button"
                    aria-pressed={chosen}
                    onClick={() => {
                      setSelectedProgram(opt.program)
                      setSelectedBranch(undefined)
                      setSelectedYear(null)
                      setSelectedSem(null)
                      chooseSection(null)
                    }}
                    className={choiceClass(chosen)}
                  >
                    {opt.program}
                  </button>
                )
              })}
            </div>
          )}
          {programOption && programOption.branches.length > 1 && (
            <label className="block">
              <span className={labelClass}>Branch</span>
              <select
                value={selectedBranch ?? programOption.branches[0]}
                onChange={(event) => setSelectedBranch(event.target.value)}
                className={inputClass}
              >
                {programOption.branches.map((branch) => <option key={branch}>{branch}</option>)}
              </select>
            </label>
          )}
          {yearOptions.length === 0 && (
            <p role="status" className="text-sm text-aura-slate">
              {cohortLoading ? "Loading years and sections…" : optionsFailed ? (
                <>
                  Could not load the years and sections.{" "}
                  <button type="button" onClick={() => void reloadOptions()} className="font-semibold text-aura-cobalt underline">
                    Try again
                  </button>
                </>
              ) : "No years and sections are listed yet."}
            </p>
          )}
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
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
                className={choiceClass(selectedYear === opt.year)}
              >
                Year {opt.year}
              </button>
            ))}
          </div>
          {activeYearOption && activeYearOption.semesters.length > 1 && (
            <label className="block">
              <span className={labelClass}>Semester</span>
              <select
                value={selectedSem ?? ""}
                onChange={(event) => { setSelectedSem(Number(event.target.value)); chooseSection(null) }}
                className={inputClass}
              >
                {activeYearOption.semesters.map((semester) => <option key={semester}>{semester}</option>)}
              </select>
            </label>
          )}
          <div className="flex justify-end">
            <Button className="max-sm:w-full" onClick={() => setStep("section")} disabled={!selectedYear || !selectedSem}>
              Next
            </Button>
          </div>
        </div>
      )}

      {step === "section" && (
        <div className="space-y-5">
          <div className="grid grid-cols-3 gap-2 sm:grid-cols-4">
            {availableSections.map((sec) => (
              <button
                key={sec}
                type="button"
                onClick={() => chooseSection(sec)}
                aria-pressed={selectedSection === sec}
                className={choiceClass(selectedSection === sec)}
              >
                {sec === "ALL" ? "Common" : sec}
              </button>
            ))}
          </div>
          <div className="flex justify-between gap-2">
            <Button variant="ghost" onClick={() => setStep("year")}>Back</Button>
            <Button
              className="max-sm:flex-1"
              onClick={() => {
                if (groupOptions.length) setStep("lab_group")
                else void handleLabGroupNext(null, null)
              }}
              disabled={!selectedSection}
            >
              Next
            </Button>
          </div>
        </div>
      )}

      {step === "lab_group" && (
        <div className="space-y-5">
          {labGroupOptions.length > 0 && (
            <div className="grid grid-cols-3 gap-2 sm:grid-cols-4">
              {labGroupOptions.map((grp) => (
                <button
                  key={grp}
                  type="button"
                  onClick={() => setSelectedLabGroup(grp)}
                  aria-pressed={chosenLabGroup === grp}
                  className={choiceClass(chosenLabGroup === grp)}
                >
                  {grp}
                </button>
              ))}
            </div>
          )}
          {tutorialOptions.length > 0 && (
            <label className="block">
              <span className={labelClass}>Tutorial group</span>
              <select
                className={inputClass}
                value={chosenTutorial ?? ""}
                onChange={(event) => setTutorial(event.target.value || null)}
              >
                <option value="">No tutorial group</option>
                {tutorialOptions.map((group) => <option key={group}>{group}</option>)}
              </select>
            </label>
          )}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <Button variant="ghost" onClick={() => setStep("section")}>Back</Button>
            <div className="flex flex-wrap justify-end gap-2">
              <Button variant="ghost" onClick={() => void handleLabGroupNext(null)}>I don&apos;t have a lab group</Button>
              <Button onClick={() => void handleLabGroupNext()} disabled={!chosenLabGroup && !chosenTutorial}>Next</Button>
            </div>
          </div>
        </div>
      )}

      {step === "electives" && (
        <div className="space-y-4">
          {electivesLoading ? (
            <p role="status" className="flex items-center gap-2 text-sm text-aura-slate">
              <Loader2 className="size-4 animate-spin" aria-hidden="true" /> Loading electives…
            </p>
          ) : electivesError ? (
            <ErrorNotice onRetry={() => void refetchElectives()}>Could not load electives.</ErrorNotice>
          ) : electives.length === 0 ? (
            <p className="text-sm text-aura-slate">No electives are listed for your year and branch.</p>
          ) : (
            <div>
              <div className="relative">
                <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-quiet" aria-hidden="true" />
                <input
                  type="search"
                  autoComplete="off"
                  value={electiveSearch}
                  onChange={(event) => setElectiveSearch(event.target.value)}
                  placeholder="Search by course name or code…"
                  aria-label="Search electives"
                  className={`${inputClass} pl-9`}
                />
              </div>
              {/* The search can hide a chosen course, so the choices are always named here. */}
              <p role="status" className="my-2.5 text-xs text-aura-slate">
                {listedElectives.length} of {electives.length} electives shown · {" "}
                {selectedElectives.length ? `Selected: ${selectedElectives.join(", ")}` : "Nothing selected yet"}
                {listedElectives.length === 0 && `. No elective matches “${electiveSearch.trim()}”`}
              </p>
              <ul className="max-h-80 divide-y divide-border overflow-y-auto rounded-xl border border-border">
                {listedElectives.map((elective) => {
                  const chosen = selectedElectives.includes(elective.course_code)
                  return (
                    <li key={elective.course_code}>
                      <button
                        type="button"
                        onClick={() => toggleElective(elective.course_code)}
                        aria-pressed={chosen}
                        className={`flex w-full items-center gap-3 px-3.5 py-3 text-left transition-colors ${chosen ? "bg-accent" : "hover:bg-muted"}`}
                      >
                        <span
                          aria-hidden="true"
                          className={`flex size-5 shrink-0 items-center justify-center rounded-md border ${
                            chosen ? "border-primary bg-primary text-primary-foreground" : "border-[var(--field-line)] bg-card"
                          }`}
                        >
                          {chosen ? <Check className="size-3.5" strokeWidth={3} /> : null}
                        </span>
                        <span className="min-w-0">
                          <span className="block text-sm font-medium text-foreground">{elective.course_name}</span>
                          <span className="text-xs text-quiet">{elective.course_code}</span>
                        </span>
                      </button>
                    </li>
                  )
                })}
              </ul>
            </div>
          )}
          <div className="flex flex-wrap justify-between gap-2">
            <Button variant="ghost" onClick={onComplete}>Skip electives for now</Button>
            <Button
              className="max-sm:flex-1"
              onClick={() => void handleSaveElectives()}
              disabled={electivesLoading || Boolean(electivesError)}
            >
              Save and show my timetable
            </Button>
          </div>
        </div>
      )}

      {(step === "saving" || saving) && (
        <p role="status" className="flex items-center justify-center gap-2 py-8 text-sm text-aura-slate">
          <Loader2 className="size-4 animate-spin text-aura-cobalt" aria-hidden="true" />
          Setting up your timetable…
        </p>
      )}
    </SurfaceCard>
  )
}
