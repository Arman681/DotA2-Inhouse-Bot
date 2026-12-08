import inspect
import unittest
from collections import defaultdict
from unittest.mock import AsyncMock, Mock, patch

import discord
from discord.ext import commands

from bot.commands.commands import attach_commands
from bot.commands.slash import FeederBot, attach_slash_commands


class SlashCommandTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.bot = FeederBot(command_prefix="?", intents=discord.Intents.none(), help_command=None)
        self.bot.dispatch = Mock()  # Keep event listeners and the network out of the test.
        self.allowed = True
        self.deps = defaultdict(Mock)
        self.deps.update({
            "is_admin_or_has_role": lambda: commands.check(lambda ctx: self.allowed),
            "is_global_admin": lambda: commands.check(lambda ctx: False),
            "get_mmr": Mock(return_value=4500),
            "active_match_ids": {},
        })
        attach_commands(self.bot, self.deps)
        attach_slash_commands(
            self.bot, markets=[{"id": "match", "label": "Match Winner"}],
            store_items=["Double-Down Tokens", "Mute a Feeder", "VIP Feeder", "Custom Role"],
        )
        self.state = self.bot._connection
        self.user_data = {"id": "111111111111111111", "username": "Player", "discriminator": "0", "avatar": None}
        self.state.user = discord.ClientUser(state=self.state, data={**self.user_data, "id": "222222222222222222"})
        self.send = self.enterContext(patch.object(commands.Context, "send", new_callable=AsyncMock))
        self.defer = self.enterContext(patch.object(discord.InteractionResponse, "defer", new_callable=AsyncMock))

    def interaction(self, name, options=()):
        data = {
            "id": str(discord.utils.time_snowflake(discord.utils.utcnow())), "type": 2, "version": 1,
            "application_id": str(self.bot.user.id), "token": "test", "guild_id": "333333333333333333",
            "channel": {"id": "444444444444444444", "type": 0, "name": "inhouse", "position": 0},
            "member": {"user": self.user_data, "roles": [], "flags": 0},
            "data": {"type": 1, "id": "555555555555555555", "name": name, "options": list(options)},
        }
        return discord.Interaction(state=self.state, data=data)

    async def prefix(self, text):
        interaction = self.interaction("mmr")
        message = discord.Message(state=self.state, channel=interaction.channel, data={
            "id": str(interaction.id), "type": 0, "content": text, "author": self.user_data,
        })
        await self.bot.invoke(await self.bot.get_context(message))

    def test_every_primary_command_except_help_has_complete_picker_metadata(self):
        self.assertEqual({c.name for c in self.bot.commands} - {"help"}, {c.name for c in self.bot.tree.get_commands()})
        for command in self.bot.tree.get_commands():
            data = command.to_dict(self.bot.tree)
            with self.subTest(command=command.name):
                self.assertEqual(data["contexts"], [0])  # Guilds only
                for field in [data, *data["options"]]:
                    self.assertTrue(1 <= len(field["description"]) <= 100)
                    self.assertNotIn(field["description"], ("…", "..."))
        for command in self.bot.commands:
            for alias in command.aliases:
                self.assertIs(self.bot.get_command(alias), command)

    async def test_slash_options_fit_every_existing_handler(self):
        member = self.interaction("mmr").user
        examples = {"confirmation": "confirm", "item": 1, "current": "Stand In", "replacement": member.mention}
        for command in self.bot.tree.get_commands():
            options = {}
            for p in command.parameters:
                if p.required:
                    if p.choices:
                        options[p.name] = p.choices[0].value
                    elif p.type is discord.AppCommandOptionType.user:
                        options[p.name] = member
                    elif p.type is discord.AppCommandOptionType.integer:
                        options[p.name] = p.min_value or 1
                    else:
                        options[p.name] = examples.get(p.name, "123456")
            if command.name in {"add", "remove"}:
                options["member"] = member
            with self.subTest(command=command.name), patch("bot.commands.slash.invoke", new_callable=AsyncMock) as invoke:
                await command.callback(self.interaction(command.name), **options)
                invoke.assert_awaited_once()
                args, kwargs = invoke.await_args
                inspect.signature(self.bot.get_command(command.name).callback).bind(*args, **kwargs)

    async def test_slash_and_custom_prefix_use_same_balance_and_alias(self):
        self.deps["get_balance"].return_value = 1500
        await self.bot.tree._call(self.interaction("balance"))
        self.defer.assert_awaited_once()
        slash_message = self.send.await_args.args[0]
        await self.prefix("?money")
        self.assertEqual(self.send.await_args.args[0], slash_message)
        self.assertIn("1500", slash_message)
        self.assertEqual(self.deps["get_balance"].call_count, 2)

    async def test_permission_denial_uses_existing_handler(self):
        self.allowed = False
        await self.bot.tree._call(self.interaction("startrsvp", [
            {"name": "time", "type": 3, "value": "8 pm"}, {"name": "games", "type": 4, "value": 2},
        ]))
        self.assertIn("permission", self.send.await_args.args[0])
        self.deps["rsvp_manager"].start_event.assert_not_called()
        await self.bot.tree._call(self.interaction("refresh_vip"))
        self.deps["reset_vip_feeder_role"].assert_not_called()

    async def test_member_picker_uses_the_selected_member_even_outside_the_cache(self):
        target_id = "666666666666666666"
        interaction = self.interaction("mmr", [{"name": "member", "type": 6, "value": target_id}])
        interaction.data["resolved"] = {
            "users": {target_id: {**self.user_data, "id": target_id, "username": "Drafter"}},
            "members": {target_id: {"roles": [], "flags": 0}},
        }
        await self.bot.tree._call(interaction)
        self.assertEqual(self.deps["get_mmr"].call_args.args[0].id, int(target_id))
        self.assertIn("Drafter", self.send.await_args.args[0])

    async def test_pose_runs_the_nested_command_as_the_selected_member(self):
        pose = self.bot.get_command("pose")
        pose.checks = [lambda ctx: ctx.author.id == int(self.user_data["id"])]
        target_id = "666666666666666666"
        interaction = self.interaction("pose", [
            {"name": "member", "type": 6, "value": target_id},
            {"name": "command", "type": 3, "value": "?mmr"},
        ])
        interaction.data["resolved"] = {
            "users": {target_id: {**self.user_data, "id": target_id, "username": "Drafter"}},
            "members": {target_id: {"roles": [], "flags": 0}},
        }
        await self.bot.tree._call(interaction)
        self.assertEqual(self.deps["get_mmr"].call_args.args[0].id, int(target_id))
        self.assertIn("Ran `mmr` as Drafter", self.send.await_args.args[0])

    async def test_prefix_and_slash_share_one_cooldown(self):
        await self.prefix("?bets")
        self.assertIn("no active match", self.send.await_args.args[0])
        await self.bot.tree._call(self.interaction("bets"))
        self.assertIn("must wait", self.send.await_args.args[0])

    async def test_rsvp_inputs_create_one_event_with_intact_time_and_notes(self):
        manager = self.deps["rsvp_manager"]
        manager.start_event = AsyncMock(return_value=({"start_at": 123456}, None))
        await self.bot.tree._call(self.interaction("startrsvp", [
            {"name": "time", "type": 3, "value": "8:30 PM"}, {"name": "games", "type": 4, "value": 2},
            {"name": "notes", "type": 3, "value": "Bring a fill if you can"},
        ]))
        manager.parse_start_time.assert_called_once_with("8:30 PM")
        manager.start_event.assert_awaited_once()
        self.assertEqual(manager.start_event.await_args.kwargs["games"], 2)
        self.assertEqual(manager.start_event.await_args.kwargs["notes"], "Bring a fill if you can")

    async def test_bet_buy_and_roster_variants(self):
        member = self.interaction("mmr").user
        cases = [
            ("bet", {"pick": "dire", "amount": "all"}, ("match", "dire", "all"), {}),
            ("buy", {"item": 4, "quantity": 2, "role_name": "Team Captain"}, (),
             {"raw_args": "4 2 'Team Captain'"}),
            ("add", {"member": member, "players": "123 456"}, (str(member.id), "123", "456"), {}),
            ("add", {"placeholder": "Stand In", "mmr": 4100}, ("Stand In", "4100"), {}),
            ("remove", {"players": "123 456"}, ("123", "456"), {}),
            ("replace", {"current": member.mention, "replacement": "Stand In", "mmr": 3500},
             (member.mention, "Stand In", "3500"), {}),
        ]
        for name, options, args, kwargs in cases:
            with self.subTest(name=name), patch("bot.commands.slash.invoke", new_callable=AsyncMock) as invoke:
                interaction = self.interaction(name)
                await self.bot.tree.get_command(name).callback(interaction, **options)
                invoke.assert_awaited_once_with(interaction, *args, **kwargs)
