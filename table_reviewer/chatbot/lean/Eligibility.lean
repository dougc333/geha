/-
  FEDVIP dental eligibility rules, in Lean 4 (no libraries needed).

  Source: 2027 GEHA dental plan brochure, Section 1 (PDF pages 7-8) and the
  TEI definitions (PDF page 50). Page numbers below are PDF pages.

  Part 1 states the rules, one constructor per rule in the brochure.
  Part 2 is the checker a chatbot can run. The member may not have said everything yet.
  Part 3 proves the checker follows the rules.
  Part 4 does the same for family members.
  Part 5 prints every case, so another program can be compared with it.

  Check it:  lean Eligibility.lean
  Print it:  lean --run Eligibility.lean
-/

namespace Fedvip
set_option linter.unusedSimpArgs false

/-! ## Part 1. The rules -/

inductive Annuity
  | immediate | disability | deferred
  | postponedNotStarted   -- MRA + 10, annuity postponed
  | postponedStarted      -- MRA + 10, and the annuity has now begun
  deriving DecidableEq, Repr

/-- Who is asking. `F` says how much is known about each fact:
    `Applicant Id` is the whole truth, `Applicant Option` is what the member has said so far. -/
inductive Applicant (F : Type → Type)
  /-- Being *eligible for* a health plan and being *enrolled in* one are separate facts.
      "One" means FEHB, PSHB or a Marketplace plan. -/
  | employee (eligibleForPlan enrolledInPlan positionExcluded : F Bool)
  /-- Temporary, intermittent and seasonal employees. The agency applies the 130-hour rule. -/
  | temporary (agencySaysEligible : F Bool)
  | annuitant (kind : F Annuity)
  | survivor (receivingAnnuity : F Bool)
  | compensationer (unableToReturnToDuty : F Bool)
  | retiredUniformed
  | familyOfRetiredUniformed (sponsorEnrolled : F Bool)
  | activeDuty
  | familyOfActiveDuty
  | formerSpouse
  | tccEnrollee
  | insurableInterest (alsoEligibleFamilyMember : F Bool)

/-- The brochure says this person may enroll. -/
inductive Eligible : Applicant Id → Prop
  | employee (enrolled : Bool) : Eligible (.employee true enrolled false)          -- p. 7
  | temporary : Eligible (.temporary true)                                          -- p. 7
  | immediate : Eligible (.annuitant .immediate)                                    -- p. 7
  | disability : Eligible (.annuitant .disability)                                  -- p. 7
  | postponedStarted : Eligible (.annuitant .postponedStarted)                      -- p. 7
  | survivor : Eligible (.survivor true)                                            -- p. 7
  | compensationer : Eligible (.compensationer true)                                -- p. 7
  | retiredUniformed : Eligible .retiredUniformed                                   -- p. 7
  | selfCertify : Eligible (.familyOfRetiredUniformed false)                        -- pp. 7, 50

/-- The brochure rules this person out, by the not-eligible list or by a condition they fail. -/
inductive Barred : Applicant Id → Prop
  | noPlan (enrolled excluded : Bool) : Barred (.employee false enrolled excluded)  -- p. 7
  | excluded (plan enrolled : Bool) : Barred (.employee plan enrolled true)         -- p. 7
  | temporary : Barred (.temporary false)                                           -- pp. 7, 8
  | deferred : Barred (.annuitant .deferred)                                        -- p. 8
  | postponed : Barred (.annuitant .postponedNotStarted)                            -- p. 7
  | survivor : Barred (.survivor false)                                             -- p. 7
  | compensationer : Barred (.compensationer false)                                 -- p. 7
  | sponsorEnrolled : Barred (.familyOfRetiredUniformed true)                       -- p. 50: covered by the sponsor
  | activeDuty : Barred .activeDuty                                                 -- p. 8
  | familyOfActiveDuty : Barred .familyOfActiveDuty                                 -- pp. 7, 8: vision only
  | formerSpouse : Barred .formerSpouse                                             -- p. 8
  | tcc : Barred .tccEnrollee                                                       -- p. 8
  | insurableInterest : Barred (.insurableInterest false)                           -- p. 8

/-! ## Part 2. The checker -/

inductive Verdict
  | yes
  | yesUnlessExcluded  -- yes, as long as the position isn't excluded by law or regulation
  | no
  | ask                -- a fact that decides it hasn't been said yet
  | notInBrochure      -- refer them to GEHA
  deriving DecidableEq, Repr

def fromAnswer (whenTrue whenFalse : Verdict) : Option Bool → Verdict
  | some true => whenTrue
  | some false => whenFalse
  | none => .ask

def check : Applicant Option → Verdict
  | .employee _ _ (some true) => .no
  | .employee none _ _ => .ask
  | .employee (some false) _ _ => .no
  | .employee (some true) _ (some false) => .yes
  | .employee (some true) _ none => .yesUnlessExcluded
  | .temporary a => fromAnswer .yes .no a
  | .annuitant none => .ask
  | .annuitant (some .immediate) => .yes
  | .annuitant (some .disability) => .yes
  | .annuitant (some .postponedStarted) => .yes
  | .annuitant (some .deferred) => .no
  | .annuitant (some .postponedNotStarted) => .no
  | .survivor a => fromAnswer .yes .no a
  | .compensationer a => fromAnswer .yes .no a
  | .retiredUniformed => .yes
  | .familyOfRetiredUniformed s => fromAnswer .no .yes s
  | .activeDuty | .familyOfActiveDuty | .formerSpouse | .tccEnrollee => .no
  | .insurableInterest f => fromAnswer .notInBrochure .no f

/-! ## Part 3. Proofs -/

/-- What was said agrees with the truth. Something not said agrees with anything. -/
def Agrees {α : Type} (said : Option α) (truth : α) : Prop := said = none ∨ said = some truth

def Fits : Applicant Option → Applicant Id → Prop
  | .employee p e x, .employee p' e' x' => Agrees p p' ∧ Agrees e e' ∧ Agrees x x'
  | .temporary a, .temporary a' => Agrees a a'
  | .annuitant k, .annuitant k' => Agrees k k'
  | .survivor a, .survivor a' => Agrees a a'
  | .compensationer a, .compensationer a' => Agrees a a'
  | .retiredUniformed, .retiredUniformed => True
  | .familyOfRetiredUniformed s, .familyOfRetiredUniformed s' => Agrees s s'
  | .activeDuty, .activeDuty => True
  | .familyOfActiveDuty, .familyOfActiveDuty => True
  | .formerSpouse, .formerSpouse => True
  | .tccEnrollee, .tccEnrollee => True
  | .insurableInterest f, .insurableInterest f' => Agrees f f'
  | _, _ => False

/-- The rules never contradict each other: no one is both eligible and ruled out. -/
theorem never_both {a : Applicant Id} (h : Eligible a) : ¬ Barred a := by
  intro b; cases h <;> cases b

/-- Whether an employee is *enrolled in* a health plan never changes the answer. -/
theorem enrollment_does_not_matter (plan excluded : Option Bool) (e₁ e₂ : Option Bool) :
    check (.employee plan e₁ excluded) = check (.employee plan e₂ excluded) := by
  rcases plan with _ | _ | _ <;> rcases excluded with _ | _ | _ <;> rfl

/-- An employee who is eligible for a health plan but turned it down can still apply. -/
theorem turned_down_plan_still_eligible : Eligible (.employee true false false) := .employee false

/-- Being enrolled doesn't rescue someone whose position is excluded. -/
theorem excluded_position_never_eligible (plan enrolled : Bool) :
    ¬ Eligible (.employee plan enrolled true) := by
  intro h; cases h

/-- An employee qualifies exactly when both conditions hold. -/
theorem employee_iff (plan enrolled excluded : Bool) :
    Eligible (.employee plan enrolled excluded) ↔ plan = true ∧ excluded = false := by
  constructor
  · intro h; cases h; exact ⟨rfl, rfl⟩
  · rintro ⟨rfl, rfl⟩; exact .employee enrolled

/-- A "yes" is right whatever the member hasn't said yet. -/
theorem yes_is_right {said : Applicant Option} {truth : Applicant Id}
    (fits : Fits said truth) (h : check said = .yes) : Eligible truth := by
  cases said <;> cases truth <;> simp only [Fits] at fits <;>
    simp_all only [check, reduceCtorEq] <;> (try exact .retiredUniformed)
  case employee.employee p e x p' e' x' =>
    obtain ⟨hp, -, hx⟩ := fits
    rcases p with _ | _ | _ <;> rcases x with _ | _ | _ <;> simp_all [check, Agrees]
    subst hp hx; exact .employee e'
  case temporary.temporary a a' =>
    rcases a with _ | _ | _ <;> simp_all [fromAnswer, Agrees]; subst fits; exact .temporary
  case annuitant.annuitant k k' =>
    rcases k with _ | k <;> (try cases k) <;> simp_all [check, Agrees] <;> subst fits
    · exact .immediate
    · exact .disability
    · exact .postponedStarted
  case survivor.survivor a a' =>
    rcases a with _ | _ | _ <;> simp_all [fromAnswer, Agrees]; subst fits; exact .survivor
  case compensationer.compensationer a a' =>
    rcases a with _ | _ | _ <;> simp_all [fromAnswer, Agrees]; subst fits; exact .compensationer
  case familyOfRetiredUniformed.familyOfRetiredUniformed a a' =>
    rcases a with _ | _ | _ <;> simp_all [fromAnswer, Agrees]; subst fits; exact .selfCertify
  case insurableInterest.insurableInterest a a' =>
    rcases a with _ | _ | _ <;> simp_all [fromAnswer]

/-- A "no" is right whatever the member hasn't said yet. -/
theorem no_is_right {said : Applicant Option} {truth : Applicant Id}
    (fits : Fits said truth) (h : check said = .no) : Barred truth := by
  cases said <;> cases truth <;> simp only [Fits] at fits <;>
    simp_all only [check, reduceCtorEq] <;>
    (try first | exact .activeDuty | exact .familyOfActiveDuty | exact .formerSpouse | exact .tcc)
  case employee.employee p e x p' e' x' =>
    obtain ⟨hp, -, hx⟩ := fits
    rcases p with _ | _ | _ <;> rcases x with _ | _ | _ <;> simp_all [Agrees] <;>
      first | exact .excluded _ _ | exact .noPlan _ _
  case temporary.temporary a a' =>
    rcases a with _ | _ | _ <;> simp_all [fromAnswer, Agrees]; subst fits; exact .temporary
  case annuitant.annuitant k k' =>
    rcases k with _ | k <;> (try cases k) <;> simp_all [check, Agrees] <;> subst fits
    · exact .deferred
    · exact .postponed
  case survivor.survivor a a' =>
    rcases a with _ | _ | _ <;> simp_all [fromAnswer, Agrees]; subst fits; exact .survivor
  case compensationer.compensationer a a' =>
    rcases a with _ | _ | _ <;> simp_all [fromAnswer, Agrees]; subst fits; exact .compensationer
  case familyOfRetiredUniformed.familyOfRetiredUniformed a a' =>
    rcases a with _ | _ | _ <;> simp_all [fromAnswer, Agrees]; subst fits; exact .sponsorEnrolled
  case insurableInterest.insurableInterest a a' =>
    rcases a with _ | _ | _ <;> simp_all [fromAnswer, Agrees]; subst fits; exact .insurableInterest

/-- "Yes, unless the position is excluded" means exactly that. -/
theorem conditional_yes_is_right {plan enrolled excluded : Option Bool} {plan' enrolled' excluded' : Bool}
    (fits : Fits (.employee plan enrolled excluded) (.employee plan' enrolled' excluded'))
    (h : check (.employee plan enrolled excluded) = .yesUnlessExcluded) :
    Eligible (.employee plan' enrolled' excluded') ↔ excluded' = false := by
  obtain ⟨hp, -, -⟩ := fits
  rw [employee_iff]
  rcases plan with _ | _ | _ <;> rcases excluded with _ | _ | _ <;> simp_all [check, Agrees]

/-- "Not in the brochure" is only said when the rules are silent. -/
theorem silent_is_right {said : Applicant Option} {truth : Applicant Id}
    (fits : Fits said truth) (h : check said = .notInBrochure) : ¬ Eligible truth ∧ ¬ Barred truth := by
  cases said <;> cases truth <;> simp only [Fits] at fits <;> simp_all only [check, reduceCtorEq]
  case employee.employee p e x p' e' x' =>
    rcases p with _ | _ | _ <;> rcases x with _ | _ | _ <;> simp_all [check]
  case annuitant.annuitant k k' =>
    rcases k with _ | k <;> (try cases k) <;> simp_all [check]
  case insurableInterest.insurableInterest a a' =>
    rcases a with _ | _ | _ <;> simp_all [fromAnswer, Agrees]
    subst fits; exact ⟨(by intro h; cases h), (by intro h; cases h)⟩
  all_goals (rename_i a _; rcases a with _ | _ | _ <;> simp_all [fromAnswer])

/-- It never asks a pointless question: when it asks, one possible answer rules the person out and another doesn't. -/
theorem asks_only_when_needed {said : Applicant Option} (h : check said = .ask) :
    ∃ t₁ t₂, Fits said t₁ ∧ Fits said t₂ ∧ Barred t₁ ∧ ¬ Barred t₂ := by
  cases said <;> (try (simp [check] at h; done))
  case employee p e x =>
    rcases p with _ | _ | _ <;> rcases x with _ | _ | _ <;> (try (simp [check] at h; done))
    all_goals
      refine ⟨.employee false (e.getD false) false, .employee true (e.getD false) false,
        ⟨?_, ?_, ?_⟩, ⟨?_, ?_, ?_⟩, .noPlan _ _, never_both (Eligible.employee _)⟩ <;>
      cases e <;> simp [Agrees]
  case annuitant k =>
    rcases k with _ | k
    · exact ⟨.annuitant .deferred, .annuitant .immediate, Or.inl rfl, Or.inl rfl, .deferred, never_both .immediate⟩
    · cases k <;> simp [check] at h
  case temporary a =>
    rcases a with _ | _ | _ <;> (try (simp [check, fromAnswer] at h; done))
    exact ⟨.temporary false, .temporary true, Or.inl rfl, Or.inl rfl, .temporary, never_both .temporary⟩
  case survivor a =>
    rcases a with _ | _ | _ <;> (try (simp [check, fromAnswer] at h; done))
    exact ⟨.survivor false, .survivor true, Or.inl rfl, Or.inl rfl, .survivor, never_both .survivor⟩
  case compensationer a =>
    rcases a with _ | _ | _ <;> (try (simp [check, fromAnswer] at h; done))
    exact ⟨.compensationer false, .compensationer true, Or.inl rfl, Or.inl rfl, .compensationer, never_both .compensationer⟩
  case familyOfRetiredUniformed a =>
    rcases a with _ | _ | _ <;> (try (simp [check, fromAnswer] at h; done))
    exact ⟨.familyOfRetiredUniformed true, .familyOfRetiredUniformed false, Or.inl rfl, Or.inl rfl, .sponsorEnrolled, never_both .selfCertify⟩
  case insurableInterest a =>
    rcases a with _ | _ | _ <;> (try (simp [check, fromAnswer] at h; done))
    exact ⟨.insurableInterest false, .insurableInterest true, Or.inl rfl, Or.inl rfl, .insurableInterest, by intro b; cases b⟩

/-! ## Part 4. Family members (PDF page 8), when every fact is known -/

inductive Relation
  | child | adoptedChild | preAdoptiveChild | stepchild | fosterChild | inLegalCustody
  deriving DecidableEq, Repr

structure Dependent where
  tricare : Bool        -- the member qualifies through the uniformed services
  relation : Relation
  age : Nat
  married : Bool
  student : Bool        -- full-time
  incapable : Bool      -- incapable of self-support
  livesWithMember : Bool
  deriving Repr

def checkDependent (d : Dependent) : Verdict :=
  if !d.tricare && (d.relation == .preAdoptiveChild || d.relation == .inLegalCustody) then .no
  else if d.tricare && d.relation == .fosterChild then .notInBrochure
  else if d.married then .no
  else if !d.tricare && (d.relation == .stepchild || d.relation == .fosterChild) && !d.livesWithMember then .no
  else if d.tricare then
    if d.age < 21 || (d.age < 23 && d.student) || d.incapable then .yes else .no
  else if d.age < 22 then .yes
  else if d.incapable then .notInBrochure   -- "under certain circumstances", which it doesn't list
  else .no

theorem married_never_covered (d : Dependent) (h : d.married = true) : checkDependent d ≠ .yes := by
  unfold checkDependent; simp only [h]; split <;> (try split) <;> simp_all

/-- Federal and Postal members: a plain "yes" always means under 22. Being a student never helps. -/
theorem federal_yes_means_under_22 (d : Dependent) (f : d.tricare = false) (h : checkDependent d = .yes) : d.age < 22 := by
  unfold checkDependent at h; simp only [f] at h
  by_cases a : d.age < 22
  · exact a
  · simp [a] at h; repeat (first | contradiction | split at h)

theorem student_never_matters_for_federal (d : Dependent) (f : d.tricare = false) (s : Bool) :
    checkDependent { d with student := s } = checkDependent d := by
  unfold checkDependent; simp [f]

/-- TRICARE members: from 23 on, only a child who can't support themselves is covered. -/
theorem tricare_23_and_over (d : Dependent) (t : d.tricare = true) (a : 23 ≤ d.age) (h : checkDependent d = .yes) : d.incapable = true := by
  unfold checkDependent at h; simp only [t] at h
  have h1 : ¬ d.age < 21 := by omega
  have h2 : ¬ d.age < 23 := by omega
  by_cases i : d.incapable = true
  · exact i
  · simp [h1, h2, i] at h; repeat (first | contradiction | split at h)

-- Worked examples. Lean refuses to compile this file if any is wrong.
example : check (.employee (some true) (some false) (some false)) = .yes := rfl            -- turned down FEHB
example : check (.employee none (some false) none) = .ask := rfl                           -- "I don't have FEHB" isn't enough
example : check (.annuitant (some .deferred)) = .no := rfl
example : checkDependent ⟨false, .child, 21, false, false, false, true⟩ = .yes := rfl
example : checkDependent ⟨false, .child, 22, false, true, false, true⟩ = .no := rfl
example : checkDependent ⟨true, .child, 22, false, true, false, true⟩ = .yes := rfl
example : checkDependent ⟨true, .child, 21, false, false, false, true⟩ = .no := rfl

/-! ## Part 5. Every case, printed -/

def word : Verdict → String
  | .yes => "YES" | .yesUnlessExcluded => "YES IF NOT EXCLUDED" | .no => "NO" | .ask => "ASK" | .notInBrochure => "NOT IN BROCHURE"

def said : Option Bool → String
  | some true => "yes" | some false => "no" | none => "not_known"

def bit (b : Bool) : String := if b then "yes" else "no"

def answers : List (Option Bool) := [some true, some false, none]
def bools : List Bool := [true, false]

def annuityName : Option Annuity → String
  | some .immediate => "immediate" | some .disability => "disability" | some .deferred => "deferred"
  | some .postponedNotStarted => "postponed_not_started" | some .postponedStarted => "postponed_started" | none => "not_known"

def relationName : Relation → String
  | .child => "child" | .adoptedChild => "adopted_child" | .preAdoptiveChild => "pre_adoptive_child"
  | .stepchild => "stepchild" | .fosterChild => "foster_child" | .inLegalCustody => "in_legal_custody"

def applicantLines : List String :=
  (answers.flatMap fun p => answers.map fun x => s!"employee|{said p}|{said x}|{word (check (.employee p none x))}")
  ++ answers.map (fun a => s!"temporary_or_seasonal_employee|{said a}|{word (check (.temporary a))}")
  ++ [some .immediate, some .disability, some .deferred, some .postponedNotStarted, some .postponedStarted, none].map
      (fun k => s!"annuitant|{annuityName k}|{word (check (.annuitant k))}")
  ++ answers.map (fun a => s!"survivor_annuitant|{said a}|{word (check (.survivor a))}")
  ++ answers.map (fun a => s!"compensationer|{said a}|{word (check (.compensationer a))}")
  ++ [s!"retired_uniformed_services|{word (check .retiredUniformed)}"]
  ++ answers.map (fun a => s!"family_of_retired_uniformed_services|{said a}|{word (check (.familyOfRetiredUniformed a))}")
  ++ [s!"active_duty|{word (check .activeDuty)}", s!"family_of_active_duty|{word (check .familyOfActiveDuty)}",
      s!"former_spouse|{word (check .formerSpouse)}", s!"tcc_enrollee|{word (check .tccEnrollee)}"]
  ++ answers.map (fun a => s!"insurable_interest_annuitant|{said a}|{word (check (.insurableInterest a))}")

def dependentLines : List String :=
  bools.flatMap fun t => [Relation.child, .adoptedChild, .preAdoptiveChild, .stepchild, .fosterChild, .inLegalCustody].flatMap fun r =>
  (List.range 31).flatMap fun a => bools.flatMap fun m => bools.flatMap fun s => bools.flatMap fun i => bools.map fun l =>
    s!"{bit t}|{relationName r}|{a}|{bit m}|{bit s}|{bit i}|{bit l}|{word (checkDependent ⟨t, r, a, m, s, i, l⟩)}"

end Fedvip

def main : IO Unit := do
  for line in Fedvip.applicantLines ++ Fedvip.dependentLines do IO.println line
