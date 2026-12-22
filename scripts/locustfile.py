"""Locust load test for Tomato AI Platform (/v1/chat/completions)."""

from __future__ import annotations

import os
from locust import HttpUser, between, task


class GatewayUser(HttpUser):
    wait_time = between(0.2, 1.0)

    def on_start(self) -> None:
        api_key = os.getenv("TOMATO_API_KEY")
        if not api_key:
            resp = self.client.post("/api/eval/team", json={"rpm": 500, "budget_inr": 10000})
            api_key = resp.json().get("api_key", "")
        self.headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

    @task(3)
    def chat_completion(self) -> None:
        self.client.post(
            "/v1/chat/completions",
            headers=self.headers,
            json={
                "model": "auto",
                "messages": [{"role": "user", "content": "Hello Tomato AI gateway"}],
            },
        )

    @task(1)
    def streaming_completion(self) -> None:
        with self.client.post(
            "/v1/chat/completions",
            headers=self.headers,
            json={
                "model": "auto",
                "stream": True,
                "messages": [{"role": "user", "content": "Stream test message"}],
            },
            stream=True,
            catch_response=True,
        ) as resp:
            if resp.status_code == 200:
                resp.success()
            else:
                resp.failure(f"HTTP {resp.status_code}")
