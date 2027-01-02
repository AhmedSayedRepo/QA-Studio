"""Version-specific release-note metadata.

Authored notes are version-specific. When an exact entry has not been prepared,
the updater uses a short localized release summary rather than showing stale
highlights or omitting the update popup completely.
"""


RELEASE_NOTE_KEYS = {'3.7.1': ('upd_note_tenants', 'upd_note_access', 'upd_note_audit', 'upd_note_experience'), '3.7.9': ('upd_note_379_openai', 'upd_note_379_performance'), '3.8.0': ('upd_note_380_handoff', 'upd_note_380_setup'), '3.8.2': ('upd_note_381_story_picker', 'upd_note_381_activity'), '3.8.4': ('upd_note_org_help', 'upd_note_invite_email', 'upd_note_saved_accounts'), '3.8.5': ('upd_note_385_identity_editor', 'upd_note_385_identity_help'), '3.8.7': ('upd_note_audit_filters', 'upd_note_org_manager_audit', 'upd_note_usage_cost_coverage'), '3.8.8': ('upd_note_audit_filters', 'upd_note_org_manager_audit', 'upd_note_usage_cost_coverage', 'upd_note_release_notes_after_restart'), '3.8.9': ('upd_note_389_mobile_layout',), '3.8.10': ('upd_note_3810_mobile_followups',), '3.9.1': ('upd_note_391_landscape_orientation',), '3.9.4': ('upd_note_failure_analysis', 'upd_note_automation_waits'), '3.9.5': ('upd_note_ai_model_refresh',), '3.9.6': ('upd_note_verified_locators', 'upd_note_regenerate', 'upd_note_automation_cases', 'upd_note_automation_filter_tips', 'upd_note_js_ready_to_run', 'upd_note_automation_fixes'), '3.9.7': ('upd_note_browser_context', 'upd_note_copy_ai_prompt', 'upd_note_more_field_types', 'upd_note_run_report', 'upd_note_reuse_verified', 'upd_note_optional_account', 'upd_note_branded_report', 'upd_note_run_fixes'), '3.9.8': ('upd_note_components', 'upd_note_existing_choice', 'upd_note_batch3', 'upd_note_run_from_ide', 'upd_note_report_steps', 'upd_note_data_driven', 'upd_note_detailed_report', 'upd_note_retry_site_down', 'upd_note_398_fixes'), '3.9.9': ('upd_note_components', 'upd_note_existing_choice', 'upd_note_batch3', 'upd_note_run_from_ide', 'upd_note_report_steps', 'upd_note_data_driven', 'upd_note_detailed_report', 'upd_note_retry_site_down', 'upd_note_398_fixes'), '4.0.0': ('upd_note_assertions_pack', 'upd_note_video_cross_browser', 'upd_note_more_components', 'upd_note_wait_scroll_pages', 'upd_note_ide_progress', 'upd_note_parallel_runs'), '4.0.1': ('upd_note_batch9_api_otp_a11y', 'upd_note_postman_export', 'upd_note_remote_automation', 'upd_note_otp_field_and_fixes'), '4.0.2': ('upd_note_phone_automation_layout',), '4.0.3': ('upd_note_batch10_visual', 'upd_note_batch10_ci_grid', 'upd_note_batch10_run_push'), '4.0.5': ('upd_note_installer_fixes',), '4.0.6': ('upd_note_batch11_devices', 'upd_note_batch11b_interactions', 'upd_note_shared_logs'), '4.0.7': ('upd_note_jira_zephyr', 'upd_note_sprint_summary_bugs', 'upd_note_sprint_report_refresh', 'upd_note_run_log_email_links', 'upd_note_settings_defaults', 'upd_note_links_in_front', 'upd_note_remote_runs_live', 'upd_note_regression_faster', 'upd_note_regression_fair_estimate', 'upd_note_jira_epics_ai'), '4.1.0': ('upd_note_org_sender_isolation', 'upd_note_android_back', 'upd_note_windows_hello', 'upd_note_mobile_menu_layout'), '4.1.7': ('upd_note_security_hardening', 'upd_note_security_sessions', 'upd_note_security_files'), '4.1.9': ('upd_note_reset_code', 'upd_note_account_emails', 'upd_note_security_hardening', 'upd_note_security_sessions', 'upd_note_security_files'), '4.2.0': ('upd_note_mobile_fingerprint_idle', 'upd_note_desktop_saved_logins', 'upd_note_jira_connect_sync'), '4.2.1': ('upd_note_ai_from_story',), '4.2.2': ('upd_note_ui_motion', 'upd_note_step_review'), '4.2.3': ('upd_note_mobile_self_update', 'upd_note_auto_wizard', 'upd_note_run_log_cases')}

# Add the keys for the next release here while implementing its features.
# release.bat stamps this draft with the version entered at its prompt, so
# release-note text never has to guess a version number in advance.
PENDING_RELEASE_NOTE_KEYS = ("upd_note_bug_drafts", "upd_note_claude_link", "upd_note_site_explore",
                             "upd_note_claude_phone", "upd_note_performance_page", "upd_note_sign_in_code",
                             "upd_note_progress_look", "upd_note_task_manager_jira", "upd_note_delete_user")

FALLBACK_RELEASE_NOTE_KEYS = ("upd_note_release_general",)


def normalize_version(version):
    return str(version or "").strip().lower().removeprefix("v")


def exact_keys_for(version):
    """Return notes authored specifically for *version*."""
    return RELEASE_NOTE_KEYS.get(normalize_version(version), ())


def keys_for(version):
    """Return exact notes, or the localized no-stale-notes release summary."""
    return exact_keys_for(version) or FALLBACK_RELEASE_NOTE_KEYS
