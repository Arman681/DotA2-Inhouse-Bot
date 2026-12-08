"""Discord's command picker and its typed inputs for the existing FeederBot commands."""

import logging
import shlex
from typing import Literal

import discord
from discord import app_commands
from discord.ext import commands

from bot.commands.commands import STORE_ITEM_ORDER, parse_discord_user_id


MMR = app_commands.Range[int, 0, 20000]
POSITION_CHOICES = [
    app_commands.Choice(name=name, value=position)
    for position, name in enumerate(
        ["1 · Carry", "2 · Mid", "3 · Offlane", "4 · Soft support", "5 · Hard support"], start=1
    )
]


class SlashContext(commands.Context):
    responded = False

    async def send(self, *args, **kwargs):
        message = await super().send(*args, **kwargs)
        self.responded = True
        return message


class FeederCommand(commands.Command):
    async def _parse_arguments(self, ctx):
        # Discord has already resolved slash options. Command.prepare still runs
        # the same checks, cooldown buckets, and invocation hooks for both forms.
        if not isinstance(ctx, SlashContext):
            await super()._parse_arguments(ctx)


class FeederBot(commands.Bot):
    def command(self, name=discord.utils.MISSING, cls=FeederCommand, *args, **kwargs):
        return super().command(name, cls, *args, **kwargs)

    async def setup_hook(self):
        try:
            await self.tree.sync()
        except discord.HTTPException:
            logging.getLogger(__name__).exception("Could not sync FeederBot's slash commands")


async def invoke(interaction, *args, **kwargs):
    name = interaction.command.name
    # These commands publish a separate channel message or update a lobby card.
    private_receipt = name in {"add", "remove", "lobby", "reset", "livematch", "bets", "pose"}
    await interaction.response.defer(ephemeral=private_receipt)
    ctx = await SlashContext.from_interaction(interaction)
    ctx.command = ctx.bot.get_command(name)
    ctx.message.mentions = [value for _, value in interaction.namespace if isinstance(value, discord.Member)]
    ctx.args = [ctx, *args]
    ctx.kwargs = kwargs
    await ctx.bot.invoke(ctx)
    interaction.command_failed = ctx.command_failed
    if not ctx.responded:
        if ctx.command_failed:
            await ctx.send(f"FeederBot couldn't complete `/{name}`.")
        else:
            await ctx.send(f"Completed `/{name}`.")


def attach_slash_commands(bot, *, markets, store_items):
    store_choices = [app_commands.Choice(name=name, value=i) for i, name in enumerate(store_items, 1)]

    def register(name, description, callback):
        command = app_commands.Command(name=name, description=description, callback=callback)
        bot.tree.add_command(app_commands.guild_only()(command))

    async def no_options(interaction):
        await invoke(interaction)

    for name, description in {
        "leaderboard": "Browse this server's players ranked by inhouse MMR.",
        "avgimp": "Rank players by average STRATZ match performance across at least four scored inhouses.",
        "ledger": "Browse the last five recorded inhouses, including MMR changes, bets and Feederbucks awards.",
        "topstats": "See who holds the server records for KDA, GPM, XPM, APM, hero damage and building damage.",
        "bets": "Show the current match's betting markets, odds, pools and results.",
        "bettingrules": "Read the rules for betting, payouts and refunds on inhouse and public matches.",
        "store": "Browse items and their Feederbucks prices in this server.",
        "dd": "Spend a token to double your inhouse MMR gain or loss before the match passes 2:00.",
        "closersvp": "Pause RSVP and fill signups while keeping the scheduled confirmation deadline.",
        "finalizersvp": "Confirm the RSVP now with at least ten signups including fills, or cancel if short.",
        "reset": "Clear the lobby roster, retire its RSVP series and post a fresh lobby card.",
        "livematch": "Move the tracked match's scoreboard to this channel and refresh it.",
        "alert": "Mention the available Discord members in a full ten-player lobby.",
        "setlivechannel": "Use this channel for the server's live match updates.",
        "stoppolling": "Stop tracking the live match and clear this server's active match state.",
        "randompoll": "Start tracking a random live public Dota match in this server.",
        "lobbyroles": "Show preferred positions for all ten players in a full lobby.",
        "refresh_vip": "Global admin only. Recreate the VIP Feeder role and restore it to active holders.",
        "refresh_custom_roles": "Global admin only. Refresh purchased custom roles and restore active holders' access.",
        "setlobbychannel": "Use this channel for new lobby cards and resets.",
    }.items():
        register(name, description, no_options)

    @app_commands.describe(member="Choose a server member. Leave blank to look up your own account.")
    async def lookup(interaction, member: discord.Member = None):
        await invoke(interaction, member)

    for name, description in {
        "mmr": "Look up the public matchmaking rating saved for you or another player.",
        "inhouse_mmr": "Look up your inhouse rating or another player's rating in this server.",
        "balance": "Check your Feederbucks balance or another member's balance in this server.",
        "dd_tokens": "Check how many double-down tokens you or another member has in this server.",
        "viewpreferredroles": "Show your preferred Dota positions or another player's preferences in ranked order.",
    }.items():
        register(name, description, lookup)

    def slash(name, description):
        def decorator(callback):
            register(name, description, callback)
            return callback
        return decorator

    @slash("cfg", "Link a Steam account and set up the player's public MMR.")
    @app_commands.describe(steam_id="Numeric Steam friend code or Steam ID.",
                           member="Defaults to you. Configuring another player requires an admin.",
                           force="Admin only. Replace the saved Steam link and fetch a fresh MMR estimate.")
    async def cfg(interaction, steam_id: str, member: discord.Member = None, force: bool = False):
        await invoke(interaction, steam_id, member, force="--force" if force else None)

    market_choices = [app_commands.Choice(name=m["label"], value=m["id"]) for m in markets]
    all_markets = app_commands.Choice(name="All markets", value="all")

    @slash("bet", "Place or increase a Feederbucks bet on an open market in the tracked match.")
    @app_commands.choices(market=market_choices)
    @app_commands.describe(market="Defaults to Match Winner. See /bets for open markets.",
                           pick="Pick a team or Over/Under. Match Winner defaults to your team if you are playing.",
                           amount="Total stake in Feederbucks, or all for your available balance. Defaults to the minimum.")
    async def bet(interaction, market: str = "match", pick: Literal["radiant", "dire", "over", "under"] = None,
                  amount: str = None):
        if amount is not None and amount.lower() != "all" and not amount.isdecimal():
            return await interaction.response.send_message("Enter a whole-number stake or `all`.", ephemeral=True)
        await invoke(interaction, *(v for v in (market, pick, amount) if v is not None))

    @slash("betmode", "Show the server's betting payout mode or choose the mode for future matches.")
    @app_commands.describe(mode="Classic pays fixed odds. Pool shares the prize pool. Leave blank to view the current mode.")
    async def betmode(interaction, mode: Literal["classic", "pool"] = None):
        await invoke(interaction, mode)

    @app_commands.describe(mode="Choose on or off. Leave blank to view the current setting.")
    async def optional_toggle(interaction, mode: Literal["on", "off"] = None):
        await invoke(interaction, mode)

    register("propmarkets", "Show or change whether future matches offer additional prop betting markets.", optional_toggle)
    register("toggle_stddev", "Show or change whether team balancing considers each team's spread of MMR.", optional_toggle)
    register("debug", "Show or change whether launching teams skips the live Steam match search.", optional_toggle)

    @slash("voidmarket", "Void selected betting markets in the current match and refund eligible stakes.")
    @app_commands.choices(market=[*market_choices, all_markets,
                                 app_commands.Choice(name="All side markets", value="side"),
                                 app_commands.Choice(name="Prop markets only", value="prop")])
    @app_commands.describe(market="Select one market or a group of markets to refund.",
                           reason="Optional explanation to record with the refund.")
    async def voidmarket(interaction, market: str, reason: str = ""):
        await invoke(interaction, market, reason=reason)

    @slash("voidbet", "Refund one player's current bets in a selected market or across all markets.")
    @app_commands.choices(market=[*market_choices, all_markets])
    @app_commands.describe(member="Member whose bets should be refunded.", market="Market to refund, or all markets.",
                           reason="Optional explanation to record with the refund.")
    async def voidbet(interaction, member: discord.Member, market: str, reason: str = ""):
        await invoke(interaction, member, market, reason=reason)

    @slash("buy", "Spend Feederbucks on double-down tokens, a match mute, or a server role.")
    @app_commands.choices(item=store_choices)
    @app_commands.describe(item="Choose an item. See /store for prices.", quantity="Token count or role periods to buy. Defaults to one.",
                           member="For Mute a Feeder, select a player in the current inhouse.",
                           role_name="Name for a new custom role. An existing custom role can be extended.")
    async def buy(interaction, item: int, quantity: app_commands.Range[int, 1] = 1,
                  member: discord.Member = None, role_name: app_commands.Range[str, 1, 100] = None):
        item_key = STORE_ITEM_ORDER[item - 1]
        if item_key == "match_mute_feeder":
            if member is None or quantity != 1 or role_name:
                return await interaction.response.send_message("For a match mute, choose one member only.", ephemeral=True)
            tokens = [str(item), member.mention]
        else:
            if member or (role_name and item_key != "role_custom_role"):
                return await interaction.response.send_message("Member is for match mutes. Role name is for custom roles.", ephemeral=True)
            tokens = [str(item), str(quantity)]
            if role_name:
                tokens.append(role_name)
        await invoke(interaction, raw_args=shlex.join(tokens))

    @slash("modifycost", "Set a store item's Feederbucks price for this server.")
    @app_commands.choices(item=store_choices)
    @app_commands.describe(item="Store item to reprice.", cost="New price in Feederbucks. Enter zero to make the item free.")
    async def modifycost(interaction, item: int, cost: app_commands.Range[int, 0]):
        await invoke(interaction, raw_args=f"{item} {cost}")

    @slash("send", "Transfer Feederbucks from your balance to another member in this server.")
    @app_commands.describe(member="Member who will receive the transfer.", amount="Number of Feederbucks to send.")
    async def send(interaction, member: discord.Member, amount: app_commands.Range[int, 1]):
        await invoke(interaction, str(amount), member.mention)

    @slash("setpreferredroles", "Rank all five Dota positions from most to least preferred for team balancing.")
    @app_commands.choices(first=POSITION_CHOICES, second=POSITION_CHOICES, third=POSITION_CHOICES,
                         fourth=POSITION_CHOICES, fifth=POSITION_CHOICES)
    @app_commands.describe(first="Most preferred position.", second="Second preference.", third="Third preference.",
                           fourth="Fourth preference.", fifth="Least preferred position.",
                           member="Defaults to you. Setting another player's preferences requires an admin.")
    async def setpreferredroles(interaction, first: int, second: int, third: int, fourth: int,
                                fifth: int, member: discord.Member = None):
        await invoke(interaction, first, second, third, fourth, fifth, member)

    @slash("deflate", "Cap a member's MMR for matchmaking while keeping their public rating visible.")
    @app_commands.describe(member="Member whose matchmaking rating to cap.", mmr="Cap from 0 to 20,000, below the player's current public MMR.")
    async def deflate(interaction, member: discord.Member, mmr: MMR):
        await invoke(interaction, str(member.id), str(mmr))

    @slash("undeflate", "Remove a player's matchmaking MMR cap for this server.")
    @app_commands.describe(player="Discord user ID or @mention of the player whose cap should be removed.")
    async def undeflate(interaction, player: str):
        await invoke(interaction, player)

    @app_commands.describe(verbose="Include player names and additional details for each entry.")
    async def verbose_list(interaction, verbose: bool = False):
        await invoke(interaction, *(["--verbose"] if verbose else []))

    register("deflated", "List the server's matchmaking MMR caps and the players they apply to.", verbose_list)
    register("separated", "List player pairs assigned to opposing teams in regular inhouses.", verbose_list)

    @app_commands.describe(first="First player in the pair.", second="Second player in the pair.")
    async def pair(interaction, first: discord.Member, second: discord.Member):
        await invoke(interaction, str(first.id), str(second.id))

    register("separate", "Keep two players on opposite teams when generating regular inhouse teams.", pair)
    register("unseparate", "Allow two previously separated players to be placed on the same regular team.", pair)

    @slash("add", "Add server members to the lobby, or add a named placeholder with an MMR.")
    @app_commands.describe(member="Choose a server member to add.", players="Space-separated Discord user IDs or @mentions for a batch.",
                           placeholder="Name for a stand-in. Use with mmr instead of member or players.", mmr="MMR for the named placeholder.")
    async def add(interaction, member: discord.Member = None, players: str = None, placeholder: str = None, mmr: int = None):
        if placeholder is not None or mmr is not None:
            if not placeholder or mmr is None or member or players:
                return await interaction.response.send_message("Provide both a placeholder name and MMR for a stand-in.", ephemeral=True)
            if parse_discord_user_id(placeholder) is not None:
                return await interaction.response.send_message("Use a placeholder name other than a Discord ID or mention.", ephemeral=True)
            return await invoke(interaction, placeholder, str(mmr))
        await invoke_roster_members(interaction, member, players)

    @slash("remove", "Remove members from the lobby by mention or ID, or remove one named placeholder.")
    @app_commands.describe(member="Choose a server member to remove.", players="Space-separated user IDs or @mentions. IDs also work for departed members.",
                           placeholder="Name of a placeholder to remove instead of members.")
    async def remove(interaction, member: discord.Member = None, players: str = None, placeholder: str = None):
        if placeholder is not None:
            if not placeholder or member or players or parse_discord_user_id(placeholder) is not None:
                return await interaction.response.send_message("Choose members or one named placeholder.", ephemeral=True)
            return await invoke(interaction, placeholder)
        await invoke_roster_members(interaction, member, players)

    @slash("replace", "Swap a lobby member or placeholder for another member or placeholder.")
    @app_commands.describe(current="Current player's Discord ID, @mention or exact placeholder name.",
                           replacement="New player's Discord ID, @mention or placeholder name.",
                           mmr="Required only when adding a new placeholder.")
    async def replace(interaction, current: str, replacement: str, mmr: int = None):
        args = [current, replacement]
        if mmr is not None:
            args.append(str(mmr))
        await invoke(interaction, *args)

    @slash("startrsvp", "Schedule an all-ranks inhouse series and open signups for players and fills.")
    @app_commands.describe(time="Next start time in Eastern time, e.g. 8:30pm or 20:30. Schedule more than an hour ahead.",
                           games="Number of games in the series, from 1 to 10.", notes="Optional event details shown on the RSVP card.")
    async def startrsvp(interaction, time: str, games: app_commands.Range[int, 1, 10],
                        notes: app_commands.Range[str, 1, 500] = None):
        args = [time, str(games)]
        if notes:
            args.append(notes)
        await invoke(interaction, *args)

    @slash("cancelrsvp", "Cancel an open, closed or confirmed RSVP event and notify its players.")
    @app_commands.describe(reason="Optional cancellation reason, up to 500 characters.")
    async def cancelrsvp(interaction, reason: app_commands.Range[str, 1, 500] = None):
        await invoke(interaction, reason=reason or "")

    @slash("removersvp", "Remove a player from an RSVP event and promote the next fill when needed.")
    @app_commands.describe(member="Member to remove from the RSVP or fill roster.")
    async def removersvp(interaction, member: discord.Member):
        await invoke(interaction, member)

    @slash("resetrsvp", "Clear the RSVP roster. Reopen signups before the deadline or retire the event afterward.")
    @app_commands.describe(confirmation="Choose confirm to clear signups and replace or retire the current card.")
    async def resetrsvp(interaction, confirmation: Literal["confirm"]):
        await invoke(interaction, confirmation)

    @slash("lobby", "Post a fresh lobby card with the current roster and end any active RSVP series.")
    @app_commands.describe(mode="Choose balanced teams or Immortal Draft. Leave blank to use this server's saved mode.")
    async def lobby(interaction, mode: Literal["regular", "immortal"] = None):
        await invoke(interaction, mode)

    @slash("setmmr", "Set a player's public MMR manually and update their current lobby rating.")
    @app_commands.describe(member="Member whose public MMR to update.", mmr="New public MMR from 0 to 20,000. Future rank refreshes may replace it.")
    async def setmmr(interaction, member: discord.Member, mmr: MMR):
        await invoke(interaction, str(mmr), member.mention)

    @slash("setpassword", "Set the inhouse lobby password displayed on this server's lobby card.")
    @app_commands.describe(password="New lobby password to display to players.")
    async def setpassword(interaction, password: str):
        await invoke(interaction, new_password=password)

    @slash("changeprefix", "Change the prefix members use for FeederBot's text commands in this server.")
    @app_commands.describe(prefix="New command prefix, for example ! or ?.")
    async def changeprefix(interaction, prefix: str):
        await invoke(interaction, prefix)

    @slash("viewlogs", "Review this server's saved configuration and admin change details.")
    @app_commands.describe(verbose="Include detailed stored settings and audit information.")
    async def viewlogs(interaction, verbose: bool = False):
        await invoke(interaction, flags="--verbose" if verbose else "")

    @slash("submitmatch", "Record a completed match by ID, update inhouse MMR and settle its bets and rewards.")
    @app_commands.describe(match_id="Numeric Dota match ID of the completed game.")
    async def submitmatch(interaction, match_id: str):
        await invoke(interaction, match_id)

    @slash("bindleague", "Link a Steam league to this server for live inhouse match tracking.")
    @app_commands.describe(league_id="Numeric Dota league ID used for your inhouses.")
    async def bindleague(interaction, league_id: str):
        await invoke(interaction, league_id)

    @slash("startpolling", "Start tracking a live match from this server's linked Dota league.")
    @app_commands.describe(match="Leave blank for the current broadcast, enter a match ID, or enter next for a newer broadcast.")
    async def startpolling(interaction, match: str = None):
        await invoke(interaction, match)

    @slash("toggle_roles", "Turn player position preferences on or off for regular team balancing.")
    @app_commands.describe(mode="Choose whether team generation should consider preferred positions.")
    async def toggle_roles(interaction, mode: Literal["on", "off"]):
        await invoke(interaction, mode)

    @slash("pose", "Global admin only. Run a FeederBot text command as a selected server member.")
    @app_commands.describe(member="Member whose identity and command permissions to use.",
                           command="Text command and arguments, e.g. mmr or bet radiant 100. The server prefix is optional.")
    async def pose(interaction, member: discord.Member, command: str):
        await invoke(interaction, member, raw=command)

    @slash("captainpolicy", "View or change how FeederBot selects captains for Immortal Draft.")
    @app_commands.choices(policy=[
        app_commands.Choice(name="Smallest MMR difference", value="min_diff"),
        app_commands.Choice(name="Two highest-rated players if close in MMR", value="top2_if_close"),
        app_commands.Choice(name="Simulate drafts for balanced teams", value="simulate"),
    ])
    @app_commands.describe(policy="Choose a captain selection method. Leave blank to view the current policy.",
                           threshold="Maximum MMR gap for top2_if_close. Defaults to 200 for that policy.")
    async def captainpolicy(interaction, policy: str = None, threshold: int = None):
        if threshold is not None and policy != "top2_if_close":
            return await interaction.response.send_message("Choose top2_if_close to set an MMR gap.", ephemeral=True)
        await invoke(interaction, policy, threshold)


async def invoke_roster_members(interaction, member, players):
    args = players.split() if players else []
    if member:
        args.insert(0, str(member.id))
    if not args:
        return await interaction.response.send_message("Choose a member, enter player IDs, or provide a placeholder.", ephemeral=True)
    if any(parse_discord_user_id(arg) is None for arg in args):
        return await interaction.response.send_message("Enter player IDs or @mentions separated by spaces.", ephemeral=True)
    await invoke(interaction, *args)
