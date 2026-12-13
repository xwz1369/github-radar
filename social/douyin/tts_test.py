import asyncio, edge_tts
async def main():
    c = edge_tts.Communicate("刷 GitHub 最烦的是什么？榜单上全是三个月前就火的。", "zh-CN-YunxiNeural", rate="+8%")
    await c.save("t1.mp3")
asyncio.run(main())
