# Activity log database roles

Run `psql -X -v ON_ERROR_STOP=1 -f scripts/audit_roles.sql` as the migration owner
on the target database after migration 0083. Reapply after recreating the table.
The script creates two non-login groups. The application can insert spent
sign-in digests and run expiry cleanup. Keep general table grants off
`spent_signins` so only expired entries can be removed by the runtime.

Use a separate non-owner runtime login with the normal application grants on
other tables. Grant it `teloverse_app`. Check that it has no ownership, schema
administration, role creation, superuser or retention privileges, including
inherited grants. Never run the API as the migration owner.

Only the separate retention worker login receives `teloverse_retention`.
Its activity pruning transaction must use `SET LOCAL ROLE teloverse_retention`.
It can delete rows and clear the address and browser fields (`ip` and
`user_agent`). It cannot change other columns or truncate the table. The ordinary place and
account purge uses the app role and appends activity as usual.
