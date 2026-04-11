import asyncio
import os
import time
from mcp.client.stdio import stdio_client, StdioServerParameters
from mcp.client.session import ClientSession

async def main():
    env = os.environ.copy()
    env["PLAYWRIGHT_BROWSERS_PATH"] = "/Users/lizhenrong/.linkedin-mcp/patchright-browsers"
    
    server_params = StdioServerParameters(
        command="python3",
        args=["-m", "linkedin_mcp_server"],
        env=env
    )
    
    print("Starting client. Waiting for background browser setup (may take a minute or two if downloading)...")
    try:
        async with stdio_client(server_params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                print("Session initialized.")
                
                # Retry loop to wait for background download
                success = False
                for i in range(12): # Wait up to 2 minutes
                    try:
                        print(f"Calling get_person_profile tool (attempt {i+1})...")
                        result = await session.call_tool(
                            "get_person_profile",
                            arguments={
                                "linkedin_username": "stickerdaniel",
                                "sections": "experience,education"
                            }
                        )
                        
                        # MCP python client might not raise exceptions for tool errors, but instead set isError=True
                        if getattr(result, "isError", False):
                            err_msg = "".join([c.text for c in result.content if hasattr(c, "text")])
                            print(f"Tool returned an error payload:\n{err_msg}")
                            if "background" in err_msg.lower() or "setup" in err_msg.lower():
                                print("Setup still in progress... waiting 10 seconds.")
                                await asyncio.sleep(10)
                                continue
                            else:
                                print(f"Unexpected Tool Error: {err_msg}")
                                break
                        
                        print("Result retrieved successfully! Saving to mcp_output.txt...")
                        with open("mcp_output.txt", "w", encoding="utf-8") as f:
                            for content in result.content:
                                f.write(getattr(content, "text", str(content)) + "\n")
                        print("Done! Check mcp_output.txt")
                        success = True
                        break
                    except Exception as e:
                        err_msg = str(e)
                        if "background" in err_msg.lower() or "setup" in err_msg.lower():
                            print("Exception: Setup in progress... waiting 10 seconds.")
                            await asyncio.sleep(10)
                        else:
                            raise e
                
                if not success:
                    print("Completed test with errors or timeouts.")
    except Exception as e:
        print(f"Connection Error: {e}")
        with open("mcp_output.txt", "w", encoding="utf-8") as f:
            f.write(f"Connection Error: {e}")

if __name__ == "__main__":
    asyncio.run(main())
