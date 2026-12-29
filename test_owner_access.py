"""Verify inbound Telegram events and outgoing payloads on a local Bot API double."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch, AsyncMock
from telegram import Update
from telegram.error import Forbidden
import test_command_menu as m
import test_bot as f
import test_disk_import as disk
import support
import extras


class Owner(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = m.Menus.asyncSetUp
    asyncTearDown = m.Menus.asyncTearDown
    dispatch = m.Menus.dispatch
    tap = m.Menus.tap

    async def member(self, actor, old="left", new="member", chat=disk.GROUP):
        start = len(self.net.calls)
        obj = {"update_id": 111, "my_chat_member":{"chat": chat, "date": 1750000000,
               "from":{**f.USER,"id":actor},
               "old_chat_member":{"status":old,"user":f.SELF},
               "new_chat_member":{"status":new,"user":f.SELF}}}
        await self.app.process_update(Update.de_json(obj,self.app.bot))
        return [p["chat_id"] for n,p in self.net.calls[start:] if n=="leaveChat"]

    async def test_unauthorised_add_and_readd(self):
        self.assertEqual(await self.member(16), [disk.GROUP["id"]])
        self.assertEqual(await self.member(15), [])
        self.assertEqual(await self.member(16,"member","left"), [])
        self.assertEqual(await self.member(16,chat=f.CHANNEL), [])

    async def test_service_event(self):
        method,p = await self.dispatch(uid=17, chat=disk.GROUP, new_chat_members=[f.SELF])
        self.assertEqual((method,p["chat_id"]),("leaveChat",disk.GROUP["id"]))

    async def test_unbound_and_failed_exit(self):
        foreign = {**disk.GROUP,"id": -123456}
        with patch.object(type(self.app.bot),"leave_chat",side_effect=Forbidden("denied")):
            await self.member(16,chat=foreign)
        start = len(self.net.calls)
        for uid in (15,16):
            for cmd in ("/dashboard","/quality 1080","/help","/start","/disk "+disk.URL):
                await self.dispatch(cmd,uid=uid,chat=foreign)
        self.assertFalse([n for n,p in self.net.calls[start:] if not n.startswith("getChat")])
        self.direct.assert_not_called()

    async def test_block_even_early_handlers(self):
        for uid,kw in ((16,{}),(15,{"via_bot":f.SELF}),(15,{"sender_chat":disk.GROUP})):
            start = len(self.net.calls)
            for cmd in ("/dashboard","/help","/quality 1080", "/screen", "/disk "+disk.URL):
                await self.dispatch(cmd,7,uid,**kw)
            self.assertFalse([n for n,p in self.net.calls[start:] if n.startswith("send")])
        self.assertEqual(extras.get(self.db,15,"quality"),"Any")
        self.direct.assert_not_called()

    async def test_owner_commands_and_threads(self):
        for topic in (None,7):
            for name in ("health","dashboard","stats","errors","growth","sources","progress",
                         "large","queue","quality","dl","disk","reels","commands","start","id"):
                with self.subTest(name=name,topic=topic):
                    method,p=await self.dispatch("/"+name+"@search_test_bot",topic,chat=disk.GROUP)
                    self.assertEqual(method,"sendMessage")
                    self.assertEqual(p["chat_id"],disk.GROUP["id"])
                    self.assertEqual(p.get("message_thread_id"),topic)
        calls=await self.tap("pick:go:dashboard",topic=7)
        self.assertIn("Active 24h",calls[-1][1]["text"])

    async def test_foreign_member_or_new_admin(self):
        for attr,value in [("count",3),("group_public",True),("creator",17)]:
            with patch.object(self.net,attr,value):
                start=len(self.net.calls)
                await self.dispatch("/health",7)
                await self.tap("pick:make:split",topic=7)
                self.assertFalse(any(n=="sendMessage" for n,p in self.net.calls[start:]))
                self.assertEqual(extras.get(self.db,15,"large"),"Any")

    async def test_verification_outage(self):
        with patch.object(support,"private_pair",side_effect=RuntimeError):
            before=len(self.net.calls)
            await self.dispatch("/health",7)
            self.assertEqual(self.net.calls[before:],[])

    async def test_private_commands(self):
        for command in ("/jobs","/history","/jobprofile","/backup","/group"):
            with self.subTest(command=command):
                start=len(self.net.calls)
                await self.dispatch(command,7)
                sent=[p["chat_id"] for n,p in self.net.calls[start:] if n=="sendMessage"]
                self.assertTrue(sent)
                self.assertEqual(set(sent),{15})

    async def test_support_and_settings_dm(self):
        for command in ("/support","/health","/dashboard","/disk","/quality","/reels"):
            _,p=await self.dispatch(command)
            self.assertEqual(p["chat_id"],15)
            self.assertFalse(p.get("protect_content"))

    async def test_screen_flags(self):
        for active in (True,False):
            stub=SimpleNamespace(id=15,has_protected_content=active)
            with patch.object(type(self.app.bot),"get_chat",AsyncMock(return_value=stub)):
                name,p=await self.dispatch("/screen")
                self.assertEqual(name,"editMessageText")
                self.assertIn("Chat protection · "+("ON" if active else "OFF"),p["text"])
                self.assertIn("New message protection · OFF",p["text"])
                self.assertNotIn("22:OFFLINE",p["text"])

    async def test_new_owner_room_works_without_rebinding(self):
        room = {**disk.GROUP,"id": -1008889991111}
        old = support.inbox_id(self.ctx)
        fake = SimpleNamespace(id=room["id"], type="supergroup", username=None,
                               active_usernames=[],linked_chat_id=None,location=None)
        botuser = SimpleNamespace(user=SimpleNamespace(id=self.app.bot.id),status="member")
        with patch.object(type(self.app.bot),"get_chat",AsyncMock(return_value=fake)),patch.object(
                type(self.app.bot),"get_chat_member", AsyncMock(return_value=botuser)):
            for cmd in ("/dashboard","/health","/disk","/quality","/commands"):
                method, item = await self.dispatch(cmd,topic=8, chat=room)
                self.assertEqual(method,"sendMessage")
                self.assertEqual(item["chat_id"],room["id"])
                self.assertEqual(item.get("message_thread_id"),8)
            _,item = await self.dispatch("/disk "+disk.URL,topic=8,chat=room)
            self.assertIn("DW-NOFILE",item["text"])
            self.assertEqual(support.inbox_id(self.ctx),old)
            self.net.creator=16
            start=len(self.net.calls)
            await self.dispatch("/health",chat=room)
            self.assertNotIn("sendMessage",[n for n,p in self.net.calls[start:]])

    async def test_shared_owner_group_keeps_diagnostics_private(self):
        room = {**disk.GROUP,"id": -1008889991112}
        with patch.object(support,"owned_private", AsyncMock(return_value=(room,5))):
            for cmd in ("/dashboard","/errors","/quality","/disk","/health","/history"):
                method,item = await self.dispatch(cmd,chat=room)
                self.assertEqual(method,"sendMessage")
                self.assertEqual(item["chat_id"],15)
            _,item = await self.dispatch("/videos",chat=room)
            self.assertEqual(item["chat_id"],room["id"])
            start=len(self.net.calls)
            await self.dispatch("/health",chat=room,uid=16)
            self.assertEqual(self.net.calls[start:],[])
