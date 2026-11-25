import os
import httpx
from openai import OpenAI

# ================= 配置区 =================
PROXY_URL = "http://170.106.176.165:8888"
GEMINI_API_KEY = "AIzaSyCMR6CJDlgD9JcxpcxS7UlHDRoJnp1Z2-4"
# ==========================================

def test_proxy_and_gemini():
    print("--- 1. 测试代理连通性与出口 IP ---")
    try:
        with httpx.Client(proxy=PROXY_URL, timeout=10) as client:  # 重点：由 proxies 改为 proxy
            # 访问 ipapi 查看当前代理出口地理位置
            ip_resp = client.get("https://ipapi.co/json/").json()
            print(f"当前出口 IP: {ip_resp.get('ip')}")
            print(f"所在地: {ip_resp.get('city')}, {ip_resp.get('country_name')}")
            
            if ip_resp.get('country_code') != 'US':
                print("警告：出口 IP 不是美国，Gemini API 可能会拦截。")
            else:
                print("确认：代理出口已切换至美国。")
    except Exception as e:
        print(f"代理连接失败: {e}")
        return

    print("\n--- 2. 测试 OpenAI SDK 兼容性调用 ---")
    try:
        # 局部注入代理，不影响全局
        http_client = httpx.Client(proxy=PROXY_URL) # 重点：由 proxies 改为 proxy
        
        client = OpenAI(
            api_key=GEMINI_API_KEY,
            base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
            http_client=http_client
        )

        print("正在发送请求至 Gemini...")
        response = client.chat.completions.create(
            model="gemini-flash-latest",
            messages=[
                {"role": "user", "content": "你是谁？你支持多模态吗如图片解析"}
            ],
            timeout=20
        )
        
        content = response.choices[0].message.content
        print(f"Gemini 响应内容: {content}")
        
        if "Proxy works!" in content:
            print("\n✅ 测试通过！你现在可以在程序中稳定使用 Gemini 了。")
        else:
            print("\n⚠️ 收到响应但内容不符，请检查模型配置。")

    except Exception as e:
        print(f"\n❌ Gemini 调用失败!")
        print(f"错误信息: {e}")

if __name__ == "__main__":
    test_proxy_and_gemini()
