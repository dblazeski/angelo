<!-- SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd. -->
<!-- SPDX-License-Identifier: GPL-2.0-or-later -->

# Approve all — implementation plan

Implemented in the working tree. The acceptance results below distinguish the
checks that passed from the checks that could not finish.

## Requested outcome

Add **Approve all** so the person can let the agent continue without accepting
each tool call.

User rulings:

- Label: **Approve all**.
- Scope: “approve any agent calls instead of asking to accept”. This includes
  calls that the existing bounded Auto mode still asks to approve.
- Lifetime: only the current open chat; clear on application restart.
- UI and UX must work across the affected approval cards, layouts and states.
- Permit ordinary dotfiles within the workspace and existing folder grants.
  Only `.agents` and `.scratch` are allowed as dot folders at any depth.
  Exclude every other dot folder from reads, listings, searches and manifests. Keep
  credential and repository-internal paths blocked. Allow `angelo_context_folder_write`
  to create and update text files in those two folders in the current working
  folder under Approve all. Keep hidden file names, deletions and new hidden roots blocked.

The existing approval modes are saved per chat. The new choice must have the
session lifetime requested above, rather than inherit that persistence.

## Interface

1. Add **Approve all** to the approval card shown in the first reference image.
   Keep the existing single-call Approve, Decline and details actions. Selecting
   Approve all enables the setting and resumes the pending call through the
   normal controller path.
2. Add **Approve all** to the Approvals menu shown in the second reference image.
   Keep Ask before changes, Auto · bounded edits and Read only.
3. Show **Approve all** as the current choice in the menu and composer while it
   is enabled. Its description must state its chat scope and restart lifetime.
4. Selecting another approval mode ends Approve all. Keep that mode's existing
   behavior. Other chats and newly created chats keep their own settings.
5. Use the shared UI controls, localization, layout measurements, focus handling
   and grant gestures. The new button must remain reachable in a narrow chat.

The card and menu must select the same setting. They must not implement separate
approval rules.

## Existing owners and patterns to reuse

These source files were read during planning. Links are relative to this file.

| Owner | Relevant behavior |
| --- | --- |
| [chat_settings.py](../../scripts/addons_core/angelo_agent/chat_settings.py) | Approval choices, stored and effective options, default mode and policy restrictions. |
| [approval_modes.py](../../scripts/addons_core/angelo_agent/approval_modes.py) | Holds approval authority for each chat and controls what can be saved or inherited. |
| [grant_authority.py](../../scripts/addons_core/angelo_agent/grant_authority.py) | Existing access to C-held consent and exact-call approval records. |
| [controller_entries.py](../../scripts/addons_core/angelo_agent/controller_entries.py) | Guarded approval and settings entry points. |
| [trusted_scripts_ui.py](../../scripts/addons_core/angelo_agent/trusted_scripts_ui.py) | Approval menu, guarded mode selection and current session-script consent controls. |
| [auto_reasons.py](../../scripts/addons_core/angelo_agent/auto_reasons.py) | Existing bounded Auto decisions and reasons that a call still asks. |
| [approval_families.py](../../scripts/addons_core/angelo_agent/approval_families.py) | Approval families, scene changes, file effects and paid calls. |
| [chat_popovers.py](../../scripts/addons_core/angelo_agent/chat_popovers.py) | Approval-menu geometry and keyboard navigation. |
| [test_native_chat_approval_choices.py](../../tests/python/angelo_agent/test_native_chat_approval_choices.py) | Existing approval-menu layout and displayed script-rule checks. |

Use mode selection as the pattern for enabling approval authority. Use the
open-chat script-consent controls as the pattern for temporary consent. Do not
turn on the person's persistent Always allow scripts preference.

## Implementation steps

### 1. Complete the approval-path inventory

Trace each approval family from admission to execution and completion. Include
already waiting calls, newly queued calls, staged native edits, script execution,
file operations, background jobs, paid generation, Generation Flows, downloads,
library operations, engine links, collaborators and worker calls.

For each path, identify where approval is required, where authority is checked
again, and how cancellation or changed state invalidates it. Include separate
flow-run cards and worker approval delivery, not only ordinary scene cards.

The controller handles queued and waiting work. It records automatic consent
on the call before it enters the existing mutation handler or native staging.
Scripts keep exact-code admission. The Project Brief and working folder check
the current grant where they write. Collaborators check again before provider
submission. Hosted workers also check the latest acknowledged lease.

### 2. Add temporary approval authority at the existing owner

- Represent Approve all as explicit consent for the current chat. Reuse the
  existing grant authority rather than relying on a UI flag or Python options
  alone.
- Enable it only through the person's existing guarded input path. An agent
  call or script cannot enable or extend its own consent.
- Keep the underlying saved approval choice. Do not serialize Approve all into
  chat options, preferences, a project or a provider session. Restart restores
  the existing saved choice.
- End the temporary consent when another mode is selected, the chat/controller
  closes, or its document binding becomes invalid. Switching to another chat
  must never transfer consent to that chat.
- User-approved Planning behavior: leave Planning through the existing
  person-controlled transition before enabling Approve all. Starting or revising
  Planning clears Approve all before Read only takes effect. Keep the existing
  Planning controls and build choices.
- Check the native ledger's supported values and cleanup behavior before
  choosing the representation. If Blender-owned source must change, run the
  upstream-overlap check and inspect the reported upstream changes first.

### 3. Apply it to every agent-call approval path

- Cover the pending call that enabled the setting, other valid calls already
  waiting in that chat, and future calls during its lifetime.
- Cover scripts, file writes, overwrites, deletions, paid calls and other valid
  calls that bounded Auto currently leaves for individual approval. Keep
  bounded Auto's existing rules separate and unchanged.
- Route automatic approvals through the existing authorization, checkpoint,
  staging, Undo, execution, result and failure paths. Record actual automatic
  execution in the existing activity/results flow.
- Carry the lead chat's consent to work performed for that chat through the
  existing worker-consent mechanism. Preserve request identity, document
  binding and revocation acknowledgements across process boundaries.
- Recheck effective consent before execution and after asynchronous preparation
  or queue waits. Turning it off prevents later automatic approvals; it does
  not undo work that already ran.
- Preserve validation, organization restrictions, confinement, resource limits,
  stale-state rejection and Stop. Approve all supplies approval, not missing
  arguments, credentials or permission to execute an invalid call.
- Distinguish approval requirements from execution refusals and required input.
  Do not silently leave a supported approval family asking in Approve all. If
  an existing contract prevents the requested behavior, present the exact
  conflict before implementation of that path.

### 4. Connect the interface and update its descriptions

Connect the card button and menu option to the same controller-owned action.
Bind a card press to that card's chat and current request, including when another
chat is displayed. Update the current-choice label, menu checkmark and script
rule description together.

Update the existing approval and execution documentation with the final scope,
lifetime and policy behavior. Check agent discoverability and any model-visible
approval-mode description. Before changing model-visible instructions, read the
model vendor's current official prompting guide. Prompt text must not grant
execution authority.

## UI and UX requirements

Keep the existing single-call Approve action primary. Make Approve all a distinct,
clearly labeled action beside the existing controls when space permits. Its
scope and lifetime must be visible at the point of selection; a tooltip alone
must not carry that information. Enabling it must not add a confirmation for
each subsequent call.

Measure the complete action group, including translated labels. Wrap or stack
actions and include their full height in the card layout when they do not fit
on one row. Do not shrink labels, overlap controls, cut off actions or require
horizontal scrolling. Keep Decline and details reachable. Use the same measured
rectangles for drawing, pointer input, keyboard focus and native consent regions.

Show the effective approval choice consistently in the menu, composer and any
existing consent description. When the composer folds controls into the + menu,
the current choice and the way to change it must remain reachable there. Do not
show Approve all as active before its consent takes effect or after it ends.

Reuse existing color, spacing, button, focus and disabled-state tokens. Preserve
the existing aimed-click and keyboard grant rules. A redraw, newly appearing
card, held key, repeated press or window-focus change must not enable the setting
or approve a different request. Explain an unavailable action with the existing
specific policy or request reason; do not leave an unexplained inactive button.

Validate the affected surfaces with this matrix. Apply relevant combinations,
including long translated labels in a narrow layout at a larger UI scale.

| Case | Required UI and UX result |
| --- | --- |
| Ordinary, script, paid and Generation Flow approvals | Approve all has the same meaning and enables the same consent. Existing details, required choices and paid-usage information remain readable. Script-consent controls do not contradict the active choice. |
| Worker and alternate approval-card presentations | The action targets the card's own chat. If a card cannot present its controls, the existing approval menu remains a usable route without an unreadable grant. |
| Wide, narrow and short editors; supported UI scales | Actions fit or stack. Card height, scrolling and hit regions match the drawn layout. The menu remains usable when composer controls fold. |
| English, long translations and right-to-left text | Complete labels and scope information remain readable. Mirrored visual order, focus order and pointer targets agree. |
| Pointer and keyboard input | Hover, pressed, focus and unavailable states are distinct. Existing Tab, activation and Escape behavior works without accidental approval. |
| Idle, waiting, preparing, running and finished calls | The action reflects the current state. Enabling resumes eligible waiting work once; answered cards do not retain live grant actions. Stop remains available during execution. |
| Ask, bounded Auto, Read only and Planning transitions | Menu, composer, consent and execution state agree immediately. Entering Planning ends Approve all; enabling Approve all first leaves Planning. |
| Policy restriction, failure, expiry and cancellation | Show the specific existing reason and actual result. Do not report enabled consent or a successful call when the operation failed. |
| Chat switch, chat closure, document change and restart | Each chat displays its own effective state. Removed consent leaves no active label or stale clickable action. Restart restores the saved choice. |

Use replayable native GUI fixtures to inspect both state and rendered controls.
Check the application's existing themes and supported platform/font conditions;
record any environment that was not checked. This is validation of the changed
approval surfaces, not a redesign of the chat or other application features.

## Acceptance and validation

The combined host run passed 1,345 tests. Subsequent focused runs passed
234 tests for dispatch and related behavior, 29 with parallel agents enabled,
211 including the additional saved-mode and new-chat cases, 171 for input
and approvals, and 9 for click coordinates and scaling. After the fixture
extension, 62 input, scaling and approval tests passed. The two-folder
restriction passed 355 approval, file, folder and checkpoint tests, including
rejection of mixed-case `.env*` names inside `.scratch`. These runs overlap.
The native library disclosure suite passed 20 checks in a short
editor, including right-to-left input and obscured disclosures.

| Area | Result |
| --- | --- |
| Card and menu | Both enable the same controller choice. The compiled app resumed a waiting write, ran a later script, changed modes and resumed a waiting delete. |
| UI | The macOS development app passed all 74 checks in the approval fixture. English at 1× and 560 px, German and Arabic at 1.5× and 440 px included measured labels and scope, pointer activation and German Tab and Return. Host tests covered folded controls, policy refusals and unavailable actions. |
| Native edits | The compiled app committed one automatically approved scene edit that matched its stage and kept the request checkpoint. One Undo removed that edit and preserved the earlier scene edit and script result. |
| Saved choice | Host tests saved and recovered the previous choice, checked each existing mode, replaced a chat, closed and reopened a controller and checked separate chats. No process-wide preference changes. |
| Planning, cancellation and policy | Host tests covered Stop planning, starting Planning, policy changes, expiry, duplicate delivery, changed reviews, script confinement and document changes. The compiled grant inventory passed. |
| Calls | Host tests covered file effects and journal entries, working-folder changes, Project Brief updates, scripts, paid generation, Flow selections, collaborator cancellation and staging failure. Dispatch checks used the controller and a stand-in at the mutation boundary for scene edits, downloads, jobs, app features, library imports, team uploads, attachments, engine fixes, links, exports and worker starts. |
| Workers | Host tests exercised first open, inherited and independent choices, a merge hold, revocation, late delivery, a refused change and unbinding. Parallel agents were also explicitly enabled in an isolated host run. |
| Hidden reads | The compiled app read files in `.agents` and `.scratch` and refused `.other`. Host tests excluded other dot folders at every depth from direct reads, listings, searches and manifests. Ordinary dotfiles remained readable. Credential and repository names, general workspace writes to hidden paths and new hidden roots stayed blocked. Late folder results were discarded after consent changed. |
| Localization | All 20 translated catalogs passed the hard checks. The changed-string scan reported zero untranslated or untranslatable strings. The full Blender catalog extractor stopped on an unknown RNA class. |

### Review resolutions

The branch review raised 13 findings. All were accepted.

1. Keep the existing eligibility checks for attaching a writable folder.
2. Exclude credentials and repository metadata from hidden reads and lists.
3. Bind asynchronous folder reads and manifests to their original consent.
4. Keep the worker's selected mode independent of arriving consent messages.
5. Hold automatic starts during a merge.
6. Check the collaborator grant after connecting and before submitting work.
7. Bind the card action to its chat, call, review revision and worker digest.
8. Keep the Flow card's itemized disclosure and current selection checks.
9. Include the lead's current consent on the first worker open.
10. Clear the grant when the worker loses its document binding.
11. Use the existing Stop planning action before enabling Approve all.
12. Open the approval picker with the scope visible from the native menu.
13. Show the policy refusal before the person tries to enable the choice.

The simplification review raised four findings. All were accepted. The mode
and UI use the same policy check. A worker reads its effective mode and current
token once in its admission check. The menu shows the full scope once and
keeps the existing script rule below it. Asynchronous tests use the shared
host wait limit. The follow-up review of the two-folder restriction found no additional issues.

### Verification limits

- The latest native suite failed on 18 Blender material assertions in the stage
  isolation check, including during the original single-call approval.
  The fixture completed its checks, including staging and Undo.
- Seven of eight performance benchmarks could not start because the measured
  load stayed above the runner's limit. The chat waiting benchmark exited
  successfully. The performance stamp remains unchanged. The current-source
  check failed and the other 33 performance host tests passed.
- The runs used isolated provider state. They did not use real accounts,
  bill for generation or run a live external integration. The UI checks used
  the macOS development build. Other platforms, fonts and themes were not
  exhaustively checked.
