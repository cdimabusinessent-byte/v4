# Secrets Rotation Runbook

## Fernet key (MT5_PROFILE_ENCRYPTION_KEY)
1. Generate a new Fernet key.
2. Decrypt all stored MT5 profiles with the old key and re-encrypt with the new key.
3. Update the secret store and restart the web tier and worker.
4. Keep the old key until the migration is verified.

## CSRF signing key
1. Generate a 32+ character random key.
2. Update the secret store and restart the web tier.
3. Existing sessions are invalidated; users log in again.

## Control API key
1. Generate a new key.
2. Update the secret store and restart.
3. Update any automation that uses the old key.

## Telegram bot token
1. Revoke the old token in Telegram.
2. Create a new token and update the secret store.
3. Restart the worker and web tier.
