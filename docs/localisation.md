# Localisation

> **Honest status: English only.** EduAssess ships one message
> catalogue — English (`eduassess_django/locale/en/LC_MESSAGES/django.po`),
> and even that is a stub: English is the source language, so its
> `msgstr` entries are intentionally empty and Django falls back to the
> English text in the templates. No other language is translated, and
> no translation quality is claimed for any language. Translations are
> wanted — see [issue #5](https://github.com/Emmanuelwonda/eduasses-oss/issues/5).

## What is translatable today (v0.8)

Key staff/guardian strings in the base, dashboard, guardian-report,
school-settings and transcript templates are marked with
`{% load i18n %}` + `{% trans "..." %}` (navigation, headings, report
sections, form actions), and pages declare
`<html lang="...">` from the active language. Everything else — most
form labels/help text, messages, the admin, report-card PDFs, AI
comment language — is still English-only. AI comment language is a
separate setting (`EDUASSESS_AI_LANGUAGE`); non-English AI output is
untested and always needs teacher approval.

Untranslated strings simply stay in English; nothing breaks, but a
partial translation will look mixed. That is the current, honest state.

## Contributing a translation

1. Copy the English stub to your language code (e.g. `fr`, `ha`, `yo`,
   `ig`, `ar`, `pt-br`):
   ```bash
   mkdir -p eduassess_django/locale/<lang>/LC_MESSAGES
   cp eduassess_django/locale/en/LC_MESSAGES/django.po \
      eduassess_django/locale/<lang>/LC_MESSAGES/django.po
   ```
2. Translate each `msgstr`. Keep placeholders/markup exactly as in the
   `msgid`. School/report terminology matters more than literal
   translation — use the words your school system actually uses.
3. Compile and test locally:
   ```bash
   cd examples/django_demo
   python manage.py compilemessages -l <lang>   # needs GNU gettext
   DJANGO_LANGUAGE_CODE=<lang> python manage.py runserver
   ```
   (The demo settings are synthetic-data only; check the dashboard,
   school-settings and a guardian report page.)
4. Open a pull request with the `.po` file (not the compiled `.mo`),
   saying which language/variant it is and whether a native speaker
   reviewed it. Mention issue #5.

Maintainers: after adding new `{% trans %}` strings, refresh the stub
with `python manage.py makemessages -l en` (from a project including
the app) so translators see the new msgids.

## Using a translation in your deployment

Set `LANGUAGE_CODE` in your Django settings (or
`DJANGO_LANGUAGE_CODE` with the production-settings shell) and ensure
`USE_I18N = True`. Per-user language switching (Django's
`LocaleMiddleware` + `set_language` view) is host-project wiring and is
not enabled by default.
