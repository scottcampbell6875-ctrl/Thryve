# Edge cases

Unusual input and timing, what the app does, and the test that checks it. Grouped by area. A file name in the test column means the whole file covers the case.

## Safety

| Case | Behaviour | Test |
|---|---|---|
| Pain reported | Every physical action leaves the plan, game warm-ups included. The final check enforces this in code, so a policy file cannot switch it off | `test_pain_before_games_removes_warmups_and_cooldowns`, `test_pain_blocks_training_even_if_the_rule_file_forgets` |
| Pain, then silence | The limit stays until someone reports the pain has gone. A game debrief without pain does not clear it | `test_pain_stays_until_someone_says_it_has_gone`, `test_a_debrief_without_pain_does_not_clear_it` |
| Bad check-in, then no check-in | Sleep, fatigue and movement limits stay until a newer reading replaces them | `test_silence_never_loosens_the_limits`, `test_waiting_out_a_movement_flag_does_not_bring_back_impact_work` |
| Only sleep and fatigue known | *Unconfirmed*, at most 240 units, and the plan asks for one movement reading | `test_two_good_answers_do_not_make_a_ready_athlete` |
| More worrying evidence | Never loosens a limit | `test_more_worrying_evidence_never_loosens_a_limit` |
| A fault in the planner | A separate check of the finished plan withdraws it and gives rest | `test_the_final_check_finds_each_kind_of_fault`, `test_a_broken_coordinator_gives_rest_not_a_bad_plan` |
| A session already finished today | Not planned again; it uses its share of the daily budget | `test_finished_training_is_not_planned_twice` |
| Plan remade at night | Sessions start at 7 AM or later | `test_a_plan_remade_at_night_waits_for_the_morning` |
| Athlete lowers their own baseline | Refused: a baseline must come from a test administrator | `test_athlete_cannot_hide_a_decline_by_lowering_the_baseline` |

## Incoming data

| Case | Behaviour | Test |
|---|---|---|
| `NaN`, broken Unicode, huge numbers, impossible dates | Refused with a clear reason | `test_bodies_that_cannot_be_stored_are_refused`, `test_absurd_numbers_are_refused` |
| Body over 256 KB | Refused | `test_oversized_bodies_are_refused` |
| Same event id, same content | Stored once | `test_a_retried_rejection_is_stored_once`, `test_a_resent_event_writes_no_second_domain_event` |
| Same event id, different content | Refused; the first stands | `test_the_same_event_id_with_new_content_is_refused` |
| Client uses an id the app reserves | Refused, so the app's own event still lands | `test_clients_cannot_take_ids_the_app_needs`, `test_a_discomfort_report_cannot_be_taken_first_by_a_client` |
| Readings arrive in a different order | Same plan | `test_arrival_order_does_not_change_the_plan` |
| Late sensor data | Kept with both the time it happened and the time it arrived | `test_late_data_keeps_both_times` |
| A typed reading against a wearable warning | A lower-trust source never replaces a verified reading while that one stands | `test_self_timed_test_does_not_replace_a_verified_one` |
| Insole 17%, camera 6%, athlete "fine" | A safety conflict stays unresolved; the cautious reading's limits apply and a person is asked to look | `test_disagreeing_sensors_never_average_a_warning_away`, `test_feeling_fine_does_not_clear_a_device_warning` |
| Camera warns, insole looks normal | Fusion runs before the rules, so the camera's limits still apply | `test_a_camera_warning_restricts_the_plan_when_the_wearable_looks_normal` |
| Disagreement that is not safety-critical | Settled toward the more reliable source; the rules see both | `test_a_conflict_that_is_not_safety_critical_is_settled_by_reliability` |
| Unsigned, forged or replayed device request | 401, the same message for every failure | `test_only_a_signed_integration_can_send_device_readings` |
| Device writes for an athlete it is not registered to | 403, the same answer as for an unknown athlete | `test_a_signed_integration_writes_only_for_athletes_its_device_is_registered_to` |
| Integration key rotated or revoked | Both keys work during rotation; a revoked key is refused | `test_integration_keys_rotate_and_revoke` |

## Time

| Case | Behaviour | Test |
|---|---|---|
| Sender moves the clock backwards or far ahead | Refused | `test_a_request_cannot_turn_the_clock_back_or_far_ahead` |
| Device clock up to 5 minutes fast | Accepted and treated as now | `test_small_clock_skew_is_accepted_and_used_now` |
| Sender in another time zone | Everything stays in the athlete's own time | `test_plan_stays_in_the_athletes_time_whatever_offset_the_sender_uses` |
| Daylight-saving change | Sessions keep their local time | `test_daylight_saving_moves_the_offset`, `test_the_plan_respects_daylight_saving` |
| Athlete turns 18 | Age comes from the birth date, so the guardian's say ends that day | `test_age_follows_the_birth_date`, `test_turning_18_ends_the_guardians_say` |
| Time passes with no new data | The state revision changes, so a stale write is refused | `test_time_alone_changes_the_revision_even_with_no_new_event` |
| A write based on an old state | 412 with the current revision | `test_a_write_based_on_an_old_state_is_refused` |

## Schedule

| Case | Behaviour | Test |
|---|---|---|
| Schedule message without a game list | Refused; the old schedule stays | `test_schedule_message_without_a_list_does_not_cancel_games` |
| Malformed schedule such as `games: {}` | Refused whole | `test_malformed_schedule_is_rejected_and_games_stay` |
| Cancel every game | Needs an explicit `all_cancelled: true` | `test_an_explicitly_empty_schedule_cancels_games` |
| New schedule lists only upcoming games | A game that has started stays in the record | `test_new_schedule_does_not_erase_a_game_already_played` |
| Same game twice, or overlapping games | Duplicates merged; overlaps kept and reported | `test_same_game_twice_is_one_and_an_overlap_is_reported` |
| No schedule at all | Unknown, not "no games" | `test_no_schedule_is_unknown_not_empty` |
| Warm-up done for one game | Still planned for the next game | `test_warmup_done_for_one_game_is_still_planned_for_the_next` |
| Season length near midnight | Days are counted on the athlete's clock | `test_the_season_counts_days_on_the_athletes_clock` |

## Goals and training blocks

| Case | Behaviour | Test |
|---|---|---|
| Goals change | A different goal gives a different plan; work serving no goal gets only a maintenance share | `test_a_different_goal_gives_a_different_plan` |
| A goal the app does not know | Said openly; it changes nothing | `test_an_unknown_goal_is_said_openly_and_changes_nothing` |
| Two goals for one test at once | Refused | `test_two_goals_for_one_test_cannot_be_opened_at_once` |
| Test taken tired | Not used to judge progress or estimate ability; the reason is shown | `test_the_state_keeps_an_unfair_test_out_of_the_ability_estimate` |
| Test under a different protocol | Not compared | `tests/test_development.py` |
| Change smaller than the test error | "No clear change"; the next round varies the exercises | `test_no_clear_change_changes_the_exercises` |
| Apparent decline | The next round is lighter inside approved bounds; at a bound a coach reviews | `test_a_decline_adapts_the_next_round_inside_its_bounds` |
| A block's weekly limit reached | Session not offered, with the reason | `test_block_frequency_and_spacing_are_enforced` |
| A block past its end | Its session pauses after 7 days until it is reviewed | `test_a_block_past_its_end_waits_for_review_instead_of_running_on` |
| Block catalog changes later | Replay gives the prescription of the time | `test_replay_uses_the_prescription_of_then_after_the_block_changes` |

## Guided sessions

| Case | Behaviour | Test |
|---|---|---|
| Finish without starting | 409 "Start the session before finishing it" | `test_a_session_never_started_cannot_be_finished` |
| Every step skipped | Recorded as skipped, not as training done | `test_finishing_with_every_step_skipped_is_not_training_done` |
| Discomfort during a session | Training stops at once and the plan is remade | `test_discomfort_stops_training_straight_away` |
| Screen from an older plan version | Refused, with the current version named | `test_stale_screen_is_refused` |

## Planning

| Case | Behaviour | Test |
|---|---|---|
| One need at a time misses a better day | An exact optimizer finds the best total; greedy is kept as the baseline | `test_the_optimizer_finds_the_best_combination` |
| A tiny gain would drop the block's session | The committed session counts 1.5 times | `test_the_open_blocks_session_is_not_traded_away_for_a_rounding_gain` |
| A combination does not fit the day | Only that combination is cut | `test_a_combination_that_does_not_fit_bans_only_that_combination` |
| `THRYVE_SOLVER=cpsat` | Accepted, as are `cp-sat` and `ortools`; an unknown value stops start-up | `test_the_solver_setting_accepts_the_documented_spellings` |
| A statistical feature wants to act | Only if approved, above a minimum change, and only to add caution | `test_an_approved_sustained_fatigue_rise_tightens_effort_and_only_that` |

## Access, consent and privacy

| Case | Behaviour | Test |
|---|---|---|
| Coaching consent withdrawn | No plan is made, by the scheduler or after a restart | `test_scheduler_does_not_use_data_without_consent`, `test_a_restart_does_not_plan_without_consent` |
| Development consent withdrawn | The block session and test estimates stop; daily coaching carries on | `test_revoking_development_consent_stops_the_block_session_and_test_estimates` |
| Consent withdrawn between two model calls | The second call is not sent | `test_consent_withdrawn_between_calls_stops_the_second_one` |
| Guardian view | No private readings, no value breakdown, no sign that a private coach was switched | `test_guardian_profile_hides_expired_private_readings`, `test_a_guardian_never_sees_the_value_breakdown`, `test_guardian_is_not_told_that_a_coach_was_switched` |
| One athlete switches a coach on | Saved for that athlete only | `test_coach_choice_belongs_to_one_athlete` |
| A profile made by hand | Cannot run the demo athlete's scenarios, clock or play | `test_a_profile_made_by_hand_cannot_drive_the_demo_athletes_scenarios` |
| Name of only spaces or symbols | Refused; names are tidied | `test_a_name_of_only_spaces_or_symbols_is_refused` |
| Another website posts to the local app | Refused | `test_other_sites_cannot_change_anything` |
| A copied session after sign-out | No longer works | `test_signing_out_ends_a_copied_token` |
| A new token on every request | Does not get around the per-address rate limit | `test_a_new_token_on_every_request_does_not_buy_a_new_allowance` |
| A burst of requests | 429 with Retry-After | `test_rate_limits_answer_429_with_retry_after` |
| Every kind of refusal | The same shape: `{detail, code}` | `test_every_refusal_has_the_same_shape` |

## Storage and events

| Case | Behaviour | Test |
|---|---|---|
| `INSERT OR REPLACE` on history | Refused by the database | `test_insert_or_replace_cannot_rewrite_history` |
| Audit row edited in the database | The chain check names the athlete | `test_the_audit_chain_shows_a_change_made_around_the_app` |
| Erased while a request runs | "Not found"; a late write is refused | `test_erased_while_a_request_runs`, `test_erasure_leaves_no_room_for_a_late_write` |
| Two people ask to erase at once | Erased once | `test_both_people_asking_to_erase_at_once_still_erases` |
| Restart with a saved database | Data kept; plans made under older rules are remade | `test_a_restart_keeps_everything`, `test_new_rules_replace_plans_at_startup` |
| Reset while someone reads | Readers never see a half-reset demo | `test_readers_never_see_a_half_reset_demo` |
| A change that rolls back | Leaves no event | `test_a_rolled_back_change_leaves_no_event` |
| A subscriber keeps failing | Retried with backoff, then a dead letter that holds later events until someone retries or skips it | `test_a_later_event_never_overtakes_an_unresolved_dead_letter` |
| Two athletes use the same event key | Both keep their events | `test_two_athletes_with_the_same_event_ids_both_keep_their_events` |
| Many writers at once | One copy of each event, no gaps in the sequence | `test_concurrent_writers_keep_one_copy_of_each_event` |
| A projection is lost | Rebuilt from the event history | `test_notifications_rebuild_exactly_from_the_event_history` |
| Replaying an old plan | Same plan, with the data and rules of the time | `test_every_past_plan_can_be_made_again`, `test_late_data_does_not_change_a_replay` |

## Language model and Copilot

| Case | Behaviour | Test |
|---|---|---|
| Wording that undoes an instruction ("you can skip this") | Refused; the template is used | `test_words_that_undo_an_instruction_are_refused` |
| Check-in words matching a safety screen | Never sent to a model | `test_checkin_words_that_match_a_screen_are_never_sent` |
| Verification call times out | Template used | `test_a_verification_timeout_falls_back_to_the_template` |
| A call would pass the daily cost cap | Not sent | `test_the_cost_cap_is_reserved_before_sending` |
| One athlete uses the whole budget | Each athlete has a limit too | `test_one_athlete_cannot_use_the_whole_model_budget` |

## What the app says

Estimates, verdicts and advice must agree with each other and read as plain statements. All in `tests/test_output_sense.py`.

| Case | Behaviour |
|---|---|
| Sessions imported without a plan version | Counted in the training load, so the brief and the athlete state agree |
| Latest test taken tired | Shown, left out of the estimate, and the reason given |
| Test taken today | "The last fair test was today"; the range is called wider only after two weeks |
| Usual range | Shown to the reading's precision; "above usual" only outside that range |
| Sustained shift | Gives the level before and after |
| Block still running, no change | "So far in this block", with no chance figure for a change of zero |
| Gap smaller than the test error | Says one fair test could show it either way |
| Action moved | Says from when to when |
| No training allowed today | "No training load is allowed today", not "0 of 0 remain" |
| Game more than a day away | Days, not hours |
| Pain reported | The plan summary says every physical activity is off |

## Operations

| Case | Behaviour | Test |
|---|---|---|
| Scheduler stops | Health check returns 503 "degraded" | `test_a_stalled_scheduler_turns_the_health_check_red` |
| One athlete fails during a scheduler run | The others are still planned | `test_one_failing_athlete_does_not_stop_the_others` |
| Unexpected error | A reference id is returned; no personal data is logged | `test_unexpected_errors_give_a_reference_and_log_no_personal_data` |
| Demo mode off | Demo sign-in, reset and clock are gone | `test_demo_doors_are_closed_outside_demo_mode` |
| Credential store locked | The app starts without the model | `test_a_locked_credential_store_does_not_stop_the_app` |

## Not covered

- A restart in the middle of a transaction is tested only through SQLite's own rollback.
- Planning across several days.
- A real message broker between services, and load beyond one process on SQLite.
