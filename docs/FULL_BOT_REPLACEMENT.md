# Bot replacement map and migration limits

| Existing bot | Market Central replacement | Migration requirement |
|---|---|---|
| Welcomer | `/welcome setup`, `/welcome test` and the existing join listener | Enable Server Members Intent in Discord and Railway before relying on real join events. |
| Ticket Tool | `/tickets setup`, private tickets, close controls and transcripts | Publish and test a Market Central panel before removing Ticket Tool. Existing open Ticket Tool tickets remain owned by that integration. |
| Carl-bot | `/moderation` commands, warnings, logs and repeat-message flood guard; safe self-role menu | Review mod log channel, permissions and role hierarchy. It is not a full custom-command / reaction-role clone. |
| Arcane | `/levels` XP, profiles, leaderboard and role rewards | Enable Message Content Intent and configure a level channel. Existing Arcane XP data is not imported. |
| InviteManager | `/referrals` invite attribution and leaderboard | Enable Server Members Intent; attribution starts from the new bot's invite snapshot and does not import old historical invite data. |
| VoiceMaster | `/voice setup` temporary private rooms, access, rename, limit and cleanup | Configure a trigger voice channel and category. Existing rooms created by VoiceMaster are not adopted. |
| Automator | `/partners` hourly partner spotlight rotation | Configure a partner channel and re-add each partner's invite/description; old Automator partner records are not imported. |
| DISBOARD / Guilds.me | `/directory` first-party in-server server listing and bump | This does not post to either external directory network. Removing them means losing their external bump/discovery services. |
| Discohook Utils | `/webhooks create` branded webhook creation | Existing webhook endpoints are credentials. Keep Discohook Utils until all 13 Discohook-created hooks are deliberately migrated or confirmed no longer needed. |

## Safe removal sequence

1. Deploy and validate Market Central commands and gateway intents.
2. Run `/setup`, `/tickets setup`, `/welcome test`, `/levels setup`, `/referrals setup`, `/voice setup`, `/moderation set-log`, and configure approved role and partner settings.
3. Test a real join, XP award, referral attribution, temporary voice creation/deletion, ticket creation/closure/transcript, moderation warning, and role menu using a test account.
4. Only then remove bots whose replacement has passed its test. Do not delete integrations that own webhook endpoints unless the webhook migration has been completed.
5. Keep the bot's permissions least-privileged. Do not give it the server OWNER or Administrator role.

## Not fully portable
Third-party XP, invite, ticket and partner histories are not imported. External server listing networks are not replicated. The bot cannot recover or migrate webhook tokens it does not possess.
