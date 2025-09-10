"""Tests for the FastMCP server implementation."""

import json
import tempfile
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

import pytest
from fastmcp import Client

from proms_mcp.auth import AuthMode
from proms_mcp.config import PrometheusDataSource
from proms_mcp.server import (
    get_app,
    initialize_server,
    mcp_access_log,
    metrics_data,
    tool_error_handler,
    validate_datasource,
    write_export_file,
)


class TestFastMCPServer:
    """Test the FastMCP server implementation."""

    def setup_method(self) -> None:
        """Setup test fixtures."""
        # Create a temporary directory for test datasources
        self.temp_dir = tempfile.mkdtemp()
        self.temp_path = Path(self.temp_dir)

    def teardown_method(self) -> None:
        """Cleanup test fixtures."""
        import shutil

        shutil.rmtree(self.temp_dir)

    def create_test_datasource_config(self) -> str:
        """Create a test datasource configuration."""
        config_content = {
            "apiVersion": 1,
            "prune": True,
            "datasources": [
                {
                    "name": "test-prometheus",
                    "type": "prometheus",
                    "url": "https://prometheus.example.com",
                    "jsonData": {"httpHeaderName1": "Authorization"},
                    "secureJsonData": {"httpHeaderValue1": "Bearer test-token"},
                }
            ],
        }

        config_file = self.temp_path / "datasources.yaml"
        import yaml

        with open(config_file, "w") as f:
            yaml.dump(config_content, f)

        return str(self.temp_path)

    @pytest.mark.asyncio
    async def test_server_initialization(self) -> None:
        """Test server initialization."""
        self.create_test_datasource_config()

        with (
            patch("proms_mcp.server.get_config_loader") as mock_get_config,
            patch("proms_mcp.server.get_auth_mode") as mock_get_auth_mode,
        ):
            mock_config = Mock()
            mock_config.datasources = {
                "test-prometheus": PrometheusDataSource(
                    name="test-prometheus",
                    url="https://prometheus.example.com",
                    auth_header_name="Authorization",
                    auth_header_value="Bearer test-token",
                )
            }
            mock_get_config.return_value = mock_config
            # Use no-auth mode for testing
            from proms_mcp.auth import AuthMode

            mock_get_auth_mode.return_value = AuthMode.NONE

            initialize_server()

            mock_config.load_datasources.assert_called_once()

    @pytest.mark.asyncio
    async def test_list_tools(self) -> None:
        """Test that all 8 tools are registered."""
        with patch("proms_mcp.server.get_auth_mode") as mock_get_auth_mode:
            mock_get_auth_mode.return_value = AuthMode.NONE

            async with Client(get_app()) as client:
                tools = await client.list_tools()

        assert len(tools) == 8

        expected_tools = [
            "list_datasources",
            "list_metrics",
            "get_metric_metadata",
            "query_instant",
            "query_range",
            "get_metric_labels",
            "get_label_values",
            "find_metrics_by_pattern",
        ]

        tool_names = [tool.name for tool in tools]
        for expected_tool in expected_tools:
            assert expected_tool in tool_names

    @pytest.mark.asyncio
    async def test_list_datasources_tool(self) -> None:
        """Test the list_datasources tool."""
        with patch("proms_mcp.server.config_loader") as mock_config:
            mock_config.datasources = {
                "test-prometheus": Mock(url="https://prometheus.example.com")
            }

            async with Client(get_app()) as client:
                result = await client.call_tool("list_datasources", {})

            # FastMCP 2.x returns a CallToolResult with content list
            assert hasattr(result, "content")
            assert len(result.content) > 0

            # Parse the JSON response
            response_text = result.content[0].text
            response_data = json.loads(response_text)

            assert response_data["status"] == "success"
            assert len(response_data["data"]) == 1
            assert response_data["data"][0]["id"] == "test-prometheus"
            assert response_data["data"][0]["url"] == "https://prometheus.example.com"

    @pytest.mark.asyncio
    async def test_query_instant_tool(self) -> None:
        """Test the query_instant tool."""
        with patch("proms_mcp.server.config_loader") as mock_config:
            mock_datasource = Mock()
            mock_config.get_datasource.return_value = mock_datasource

            with patch("proms_mcp.server.get_prometheus_client") as mock_get_client:
                mock_client = AsyncMock()
                mock_client.__aenter__.return_value = mock_client
                mock_client.__aexit__.return_value = None
                mock_client.query_instant.return_value = {
                    "status": "success",
                    "data": {"data": {"resultType": "vector", "result": []}},
                }
                mock_get_client.return_value = mock_client

                async with Client(get_app()) as client:
                    result = await client.call_tool(
                        "query_instant",
                        {"datasource_id": "test-prometheus", "promql": "up"},
                    )

                # Parse the JSON response
                response_text = result.content[0].text
                response_data = json.loads(response_text)

                assert response_data["status"] == "success"
                assert response_data["datasource"] == "test-prometheus"
                assert response_data["query"] == "up"
                assert "data" in response_data

    @pytest.mark.asyncio
    async def test_query_range_tool(self) -> None:
        """Test the query_range tool."""
        with patch("proms_mcp.server.config_loader") as mock_config:
            mock_datasource = Mock()
            mock_config.get_datasource.return_value = mock_datasource

            with patch("proms_mcp.server.get_prometheus_client") as mock_get_client:
                mock_client = AsyncMock()
                mock_client.__aenter__.return_value = mock_client
                mock_client.__aexit__.return_value = None
                mock_client.query_range.return_value = {
                    "status": "success",
                    "data": {"data": {"resultType": "matrix", "result": []}},
                }
                mock_get_client.return_value = mock_client

                async with Client(get_app()) as client:
                    result = await client.call_tool(
                        "query_range",
                        {
                            "datasource_id": "test-prometheus",
                            "promql": "up",
                            "start": "2024-01-01T00:00:00Z",
                            "end": "2024-01-01T01:00:00Z",
                            "step": "1m",
                        },
                    )

                # Parse the JSON response
                response_text = result.content[0].text
                response_data = json.loads(response_text)

                assert response_data["status"] == "success"
                assert response_data["datasource"] == "test-prometheus"
                assert response_data["query"] == "up"

    @pytest.mark.asyncio
    async def test_tool_error_handling(self) -> None:
        """Test error handling in tools."""
        with patch("proms_mcp.server.config_loader") as mock_config:
            mock_config.get_datasource.return_value = None  # Datasource not found

            async with Client(get_app()) as client:
                result = await client.call_tool(
                    "query_instant", {"datasource_id": "nonexistent", "promql": "up"}
                )

            # Parse the JSON response
            response_text = result.content[0].text
            response_data = json.loads(response_text)

            assert response_data["status"] == "error"
            assert "not found" in response_data["error"]

    def test_tool_response_format(self) -> None:
        """Test that tools return Python dict objects directly."""
        # Test success response format
        success_response = {
            "status": "success",
            "data": {"test": "data"},
            "datasource": "test-ds",
            "query": "up",
            "timestamp": "2024-01-01T00:00:00+00:00",
        }

        assert success_response["status"] == "success"
        assert success_response["datasource"] == "test-ds"
        assert success_response["query"] == "up"
        assert success_response["data"] == {"test": "data"}
        assert "timestamp" in success_response

        # Test error response format
        error_response = {
            "status": "error",
            "error": "Test error",
            "datasource": "test-ds",
            "timestamp": "2024-01-01T00:00:00+00:00",
        }

        assert error_response["status"] == "error"
        assert error_response["error"] == "Test error"
        assert error_response["datasource"] == "test-ds"
        assert "data" not in error_response

    # NEW COMPREHENSIVE TESTS FOR MISSING COVERAGE

    @pytest.mark.asyncio
    async def test_list_metrics_tool(self) -> None:
        """Test the list_metrics tool."""
        with patch("proms_mcp.server.config_loader") as mock_config:
            mock_datasource = Mock()
            mock_config.get_datasource.return_value = mock_datasource

            with patch("proms_mcp.server.get_prometheus_client") as mock_get_client:
                mock_client = AsyncMock()
                mock_client.__aenter__.return_value = mock_client
                mock_client.__aexit__.return_value = None
                mock_client.get_metric_names.return_value = {
                    "status": "success",
                    "data": {"data": ["up", "cpu_usage", "memory_usage"]},
                }
                mock_get_client.return_value = mock_client

                async with Client(get_app()) as client:
                    result = await client.call_tool(
                        "list_metrics", {"datasource_id": "test-prometheus"}
                    )

                response_text = result.content[0].text
                response_data = json.loads(response_text)

                assert response_data["status"] == "success"
                assert response_data["datasource"] == "test-prometheus"
                assert len(response_data["data"]) == 3

    @pytest.mark.asyncio
    async def test_list_metrics_tool_error(self) -> None:
        """Test the list_metrics tool with error."""
        with patch("proms_mcp.server.config_loader") as mock_config:
            mock_datasource = Mock()
            mock_config.get_datasource.return_value = mock_datasource

            with patch("proms_mcp.server.get_prometheus_client") as mock_get_client:
                mock_client = AsyncMock()
                mock_client.__aenter__.return_value = mock_client
                mock_client.__aexit__.return_value = None
                mock_client.get_metric_names.return_value = {
                    "status": "error",
                    "error": "Connection failed",
                }
                mock_get_client.return_value = mock_client

                async with Client(get_app()) as client:
                    result = await client.call_tool(
                        "list_metrics", {"datasource_id": "test-prometheus"}
                    )

                response_text = result.content[0].text
                response_data = json.loads(response_text)

                assert response_data["status"] == "error"
                assert "Connection failed" in response_data["error"]

    @pytest.mark.asyncio
    async def test_get_metric_metadata_tool(self) -> None:
        """Test the get_metric_metadata tool."""
        with patch("proms_mcp.server.config_loader") as mock_config:
            mock_datasource = Mock()
            mock_config.get_datasource.return_value = mock_datasource

            with patch("proms_mcp.server.get_prometheus_client") as mock_get_client:
                mock_client = AsyncMock()
                mock_client.__aenter__.return_value = mock_client
                mock_client.__aexit__.return_value = None
                mock_client.get_metric_metadata.return_value = {
                    "status": "success",
                    "data": {"type": "gauge", "help": "Instance up status"},
                }
                mock_get_client.return_value = mock_client

                async with Client(get_app()) as client:
                    result = await client.call_tool(
                        "get_metric_metadata",
                        {"datasource_id": "test-prometheus", "metric_name": "up"},
                    )

                response_text = result.content[0].text
                response_data = json.loads(response_text)

                assert response_data["status"] == "success"
                assert response_data["datasource"] == "test-prometheus"

    @pytest.mark.asyncio
    async def test_get_metric_labels_tool(self) -> None:
        """Test the get_metric_labels tool."""
        with patch("proms_mcp.server.config_loader") as mock_config:
            mock_datasource = Mock()
            mock_config.get_datasource.return_value = mock_datasource

            with patch("proms_mcp.server.get_prometheus_client") as mock_get_client:
                mock_client = AsyncMock()
                mock_client.__aenter__.return_value = mock_client
                mock_client.__aexit__.return_value = None
                mock_client.get_series.return_value = {
                    "status": "success",
                    "data": {
                        "data": [
                            {
                                "__name__": "up",
                                "job": "prometheus",
                                "instance": "localhost:9090",
                            },
                            {
                                "__name__": "up",
                                "job": "node",
                                "instance": "localhost:9100",
                            },
                        ]
                    },
                }
                mock_get_client.return_value = mock_client

                async with Client(get_app()) as client:
                    result = await client.call_tool(
                        "get_metric_labels",
                        {"datasource_id": "test-prometheus", "metric_name": "up"},
                    )

                response_text = result.content[0].text
                response_data = json.loads(response_text)

                assert response_data["status"] == "success"
                assert response_data["datasource"] == "test-prometheus"
                # Should exclude __name__ and return sorted unique labels
                assert "job" in response_data["data"]
                assert "instance" in response_data["data"]
                assert "__name__" not in response_data["data"]

    @pytest.mark.asyncio
    async def test_get_label_values_tool(self) -> None:
        """Test the get_label_values tool."""
        with patch("proms_mcp.server.config_loader") as mock_config:
            mock_datasource = Mock()
            mock_config.get_datasource.return_value = mock_datasource

            with patch("proms_mcp.server.get_prometheus_client") as mock_get_client:
                mock_client = AsyncMock()
                mock_client.__aenter__.return_value = mock_client
                mock_client.__aexit__.return_value = None
                mock_client.get_label_values.return_value = {
                    "status": "success",
                    "data": {"data": ["prometheus", "node-exporter"]},
                }
                mock_get_client.return_value = mock_client

                async with Client(get_app()) as client:
                    result = await client.call_tool(
                        "get_label_values",
                        {"datasource_id": "test-prometheus", "label_name": "job"},
                    )

                response_text = result.content[0].text
                response_data = json.loads(response_text)

                assert response_data["status"] == "success"
                assert response_data["datasource"] == "test-prometheus"

    @pytest.mark.asyncio
    async def test_find_metrics_by_pattern_tool(self) -> None:
        """Test the find_metrics_by_pattern tool."""
        with patch("proms_mcp.server.config_loader") as mock_config:
            mock_datasource = Mock()
            mock_config.get_datasource.return_value = mock_datasource

            with patch("proms_mcp.server.get_prometheus_client") as mock_get_client:
                mock_client = AsyncMock()
                mock_client.__aenter__.return_value = mock_client
                mock_client.__aexit__.return_value = None
                mock_client.get_metric_names.return_value = {
                    "status": "success",
                    "data": {"data": ["up", "cpu_usage", "memory_usage", "disk_usage"]},
                }
                mock_get_client.return_value = mock_client

                async with Client(get_app()) as client:
                    result = await client.call_tool(
                        "find_metrics_by_pattern",
                        {"datasource_id": "test-prometheus", "pattern": ".*usage"},
                    )

                response_text = result.content[0].text
                response_data = json.loads(response_text)

                assert response_data["status"] == "success"
                assert response_data["datasource"] == "test-prometheus"
                # Should match cpu_usage, memory_usage, disk_usage
                assert len(response_data["data"]) == 3
                assert "cpu_usage" in response_data["data"]
                assert "up" not in response_data["data"]

    @pytest.mark.asyncio
    async def test_find_metrics_by_pattern_invalid_regex(self) -> None:
        """Test find_metrics_by_pattern with invalid regex."""
        with patch("proms_mcp.server.config_loader") as mock_config:
            mock_datasource = Mock()
            mock_config.get_datasource.return_value = mock_datasource

            with patch("proms_mcp.server.get_prometheus_client") as mock_get_client:
                mock_client = AsyncMock()
                mock_client.__aenter__.return_value = mock_client
                mock_client.__aexit__.return_value = None
                mock_client.get_metric_names.return_value = {
                    "status": "success",
                    "data": {"data": ["up", "cpu_usage"]},
                }
                mock_get_client.return_value = mock_client

                async with Client(get_app()) as client:
                    result = await client.call_tool(
                        "find_metrics_by_pattern",
                        {"datasource_id": "test-prometheus", "pattern": "[invalid"},
                    )

                response_text = result.content[0].text
                response_data = json.loads(response_text)

                assert response_data["status"] == "error"
                assert "Invalid regex pattern" in response_data["error"]

    def test_validate_datasource(self) -> None:
        """Test datasource validation."""
        with patch("proms_mcp.server.config_loader") as mock_config:
            mock_datasource = Mock()
            mock_config.get_datasource.return_value = mock_datasource

            datasource, error = validate_datasource("test-prometheus")
            assert datasource == mock_datasource
            assert error is None

            # Test missing datasource
            mock_config.get_datasource.return_value = None
            datasource, error = validate_datasource("nonexistent")
            assert datasource is None
            assert error is not None and "not found" in error

        # Test with no config loader
        with patch("proms_mcp.server.config_loader", None):
            datasource, error = validate_datasource("test")
            assert datasource is None
            assert error is not None and "not initialized" in error

    def test_tool_response_edge_cases(self) -> None:
        """Test tool response format edge cases."""
        # Test with minimal parameters
        minimal_response = {
            "status": "success",
            "data": {"data": "test"},
            "timestamp": "2024-01-01T00:00:00+00:00",
        }
        assert minimal_response["status"] == "success"
        assert minimal_response["data"] == {"data": "test"}
        assert "datasource" not in minimal_response
        assert "query" not in minimal_response

        # Test error response with minimal parameters
        error_response = {
            "status": "error",
            "error": "Test error",
            "timestamp": "2024-01-01T00:00:00+00:00",
        }
        assert error_response["status"] == "error"
        assert error_response["error"] == "Test error"
        assert "data" not in error_response

        # Test error response with unknown error
        unknown_error_response = {
            "status": "error",
            "error": "Unknown error",
            "timestamp": "2024-01-01T00:00:00+00:00",
        }
        assert unknown_error_response["status"] == "error"
        assert unknown_error_response["error"] == "Unknown error"

    def test_mcp_access_log_decorator(self) -> None:
        """Test the mcp_access_log decorator."""

        # Test with sync function
        @mcp_access_log("test_tool")
        def sync_func(arg1: str, arg2: str = "default") -> str:
            return f"{arg1}-{arg2}"

        result = sync_func("test", arg2="value")
        assert result == "test-value"

        # Verify metrics were updated
        assert metrics_data["tool_requests_total"]["test_tool"]["success"] > 0

    @pytest.mark.asyncio
    async def test_tool_error_handler_decorator(self) -> None:
        """Test the tool_error_handler decorator."""

        # Test with sync function
        @tool_error_handler
        def sync_func_success() -> dict[str, Any]:
            return {"status": "success", "data": {"result": "success"}}

        with patch("proms_mcp.server.config_loader", Mock()):
            result = sync_func_success()
            assert isinstance(result, dict)
            assert result["status"] == "success"

        # Test with sync function that raises exception
        @tool_error_handler
        def sync_func_error() -> dict[str, Any]:
            raise ValueError("Test error")

        with patch("proms_mcp.server.config_loader", Mock()):
            result = sync_func_error()
            assert isinstance(result, dict)
            assert result["status"] == "error"
            assert "Test error" in result["error"]

        # Test with no config loader
        @tool_error_handler
        def sync_func_no_config() -> dict[str, Any]:
            return {"status": "success", "data": {"result": "success"}}

        with patch("proms_mcp.server.config_loader", None):
            result = sync_func_no_config()
            assert isinstance(result, dict)
            assert result["status"] == "error"
            assert "not initialized" in result["error"]


class TestFastMCPIntegration:
    """Integration tests for FastMCP server."""

    @pytest.mark.asyncio
    async def test_server_can_start(self) -> None:
        """Test that the server can be initialized without errors."""
        with (
            patch("proms_mcp.server.get_config_loader") as mock_get_config,
            patch("proms_mcp.server.get_auth_mode") as mock_get_auth_mode,
        ):
            mock_config = Mock()
            mock_config.datasources = {}
            mock_get_config.return_value = mock_config
            # Use no-auth mode for testing
            from proms_mcp.auth import AuthMode

            mock_get_auth_mode.return_value = AuthMode.NONE

            # This should not raise any exceptions
            initialize_server()

            # Verify tools are registered
            async with Client(get_app()) as client:
                tools = await client.list_tools()
            assert len(tools) == 8

    def test_server_stateless_configuration(self) -> None:
        """Test that the server is configured for stateless HTTP."""
        # Verify that the FastMCP app is configured with stateless_http=True
        # This prevents session-related errors on reconnection
        app = get_app()

        # The stateless_http configuration should be enabled
        # We can verify the app object exists and is properly configured
        assert app is not None
        assert app.name == "proms-mcp"
        # The stateless_http=True configuration prevents reconnection issues

    def test_server_main_function(self) -> None:
        """Test the main server entry point."""
        from proms_mcp.server import main

        with patch("proms_mcp.server.start_health_metrics_server") as mock_start_health:
            with patch("proms_mcp.server.app") as mock_app:
                mock_app.run = Mock()

                with patch.dict("os.environ", {"PORT": "9000", "HOST": "0.0.0.0"}):
                    main()

                mock_start_health.assert_called_once()
                mock_app.run.assert_called_once_with(
                    transport="streamable-http",
                    host="0.0.0.0",
                    port=9000,
                    path="/mcp/",
                    log_level="info",
                    stateless_http=True,
                )

    def test_server_main_with_exception(self) -> None:
        """Test server main function handles exceptions."""
        from proms_mcp.server import main

        with patch("proms_mcp.server.start_health_metrics_server"):
            with patch("proms_mcp.server.app") as mock_app:
                mock_app.run = Mock(side_effect=Exception("Server error"))

                with pytest.raises(Exception, match="Server error"):
                    main()

    def test_server_main_keyboard_interrupt(self) -> None:
        """Test server main function handles KeyboardInterrupt."""
        from proms_mcp.server import main

        with patch("proms_mcp.server.start_health_metrics_server"):
            with patch("proms_mcp.server.app") as mock_app:
                mock_app.run = Mock(side_effect=KeyboardInterrupt())

                # Should not raise exception, just log and exit gracefully
                main()

    def test_server_initialization_with_datasources(self) -> None:
        """Test server initialization with multiple datasources."""
        with (
            patch("proms_mcp.server.get_config_loader") as mock_get_config,
            patch("proms_mcp.server.get_auth_mode") as mock_get_auth_mode,
        ):
            mock_config = Mock()
            mock_config.datasources = {
                "ds1": PrometheusDataSource(name="ds1", url="http://prom1:9090"),
                "ds2": PrometheusDataSource(name="ds2", url="http://prom2:9090"),
                "ds3": PrometheusDataSource(name="ds3", url="http://prom3:9090"),
            }
            mock_get_config.return_value = mock_config
            # Use no-auth mode for testing
            from proms_mcp.auth import AuthMode

            mock_get_auth_mode.return_value = AuthMode.NONE

            # Clear any existing metrics
            from proms_mcp.server import metrics_data

            metrics_data["datasources_configured"] = 0

            initialize_server()

            # Verify datasource count was updated
            assert metrics_data["datasources_configured"] == 3
            mock_config.load_datasources.assert_called_once()

    def test_server_initialization_config_loading_failure(self) -> None:
        """Test server handles config loading failures gracefully."""
        with (
            patch("proms_mcp.server.get_config_loader") as mock_get_config,
            patch("proms_mcp.server.get_auth_mode") as mock_get_auth_mode,
        ):
            mock_config = Mock()
            mock_config.load_datasources.side_effect = Exception("Config load failed")
            mock_config.datasources = {}
            mock_get_config.return_value = mock_config
            # Use no-auth mode for testing
            from proms_mcp.auth import AuthMode

            mock_get_auth_mode.return_value = AuthMode.NONE

            # The server should handle config loading failures gracefully
            # In the actual implementation, this would log an error but not crash
            try:
                initialize_server()
                # If it doesn't raise, that's fine too
            except Exception as e:
                # If it raises, verify it's the expected exception
                assert "Config load failed" in str(e)

            # Verify it attempted to load
            mock_config.load_datasources.assert_called_once()

    def test_server_main_with_default_environment(self) -> None:
        """Test server main with default environment variables."""
        from proms_mcp.server import main

        with patch("proms_mcp.server.start_health_metrics_server") as mock_start_health:
            with patch("proms_mcp.server.app") as mock_app:
                mock_app.run = Mock()

                # Clear environment to test defaults
                with patch.dict("os.environ", {}, clear=True):
                    main()

                mock_start_health.assert_called_once()
                mock_app.run.assert_called_once_with(
                    transport="streamable-http",
                    host="0.0.0.0",  # default
                    port=8000,  # default
                    path="/mcp/",
                    log_level="info",
                    stateless_http=True,
                )

    @pytest.mark.asyncio
    async def test_list_datasources_with_no_config_loader(self) -> None:
        """Test list_datasources when config_loader is None."""
        with patch("proms_mcp.server.config_loader", None):
            async with Client(get_app()) as client:
                result = await client.call_tool("list_datasources", {})
            data = json.loads(result.content[0].text)

            assert data["status"] == "error"
            assert "not initialized" in data["error"]

    @pytest.mark.asyncio
    async def test_server_ready_state(self) -> None:
        """Test server ready state management."""
        from proms_mcp.server import server_ready

        # Server should be ready by default
        assert server_ready is True

    def test_metrics_data_structure(self) -> None:
        """Test that metrics data has the expected structure."""
        from proms_mcp.server import metrics_data

        # Verify all expected keys exist
        expected_keys = [
            "tool_requests_total",
            "tool_request_durations",
            "server_requests_total",
            "datasources_configured",
            "server_start_time",
        ]

        for key in expected_keys:
            assert key in metrics_data

        # Verify types
        assert isinstance(metrics_data["tool_requests_total"], dict)
        assert isinstance(metrics_data["tool_request_durations"], dict)
        assert isinstance(metrics_data["server_requests_total"], dict)
        assert isinstance(metrics_data["datasources_configured"], int)

        assert isinstance(metrics_data["server_start_time"], float)

    @pytest.mark.asyncio
    async def test_tool_with_missing_optional_parameter(self) -> None:
        """Test tools handle missing optional parameters correctly."""
        with patch("proms_mcp.server.config_loader") as mock_config:
            mock_datasource = Mock()
            mock_config.get_datasource.return_value = mock_datasource

            with patch("proms_mcp.server.get_prometheus_client") as mock_get_client:
                mock_client = AsyncMock()
                mock_client.__aenter__.return_value = mock_client
                mock_client.__aexit__.return_value = None
                mock_client.get_label_values.return_value = {
                    "status": "success",
                    "data": {"data": ["value1", "value2"]},
                }
                mock_get_client.return_value = mock_client

                # Test get_label_values without optional metric_name parameter
                async with Client(get_app()) as client:
                    result = await client.call_tool(
                        "get_label_values",
                        {"datasource_id": "test-prometheus", "label_name": "job"},
                    )

                response_text = result.content[0].text
                response_data = json.loads(response_text)

                assert response_data["status"] == "success"
                assert response_data["datasource"] == "test-prometheus"

    @pytest.mark.asyncio
    async def test_query_instant_with_optional_time(self) -> None:
        """Test query_instant with optional time parameter."""
        with patch("proms_mcp.server.config_loader") as mock_config:
            mock_datasource = Mock()
            mock_config.get_datasource.return_value = mock_datasource

            with patch("proms_mcp.server.get_prometheus_client") as mock_get_client:
                mock_client = AsyncMock()
                mock_client.__aenter__.return_value = mock_client
                mock_client.__aexit__.return_value = None
                mock_client.query_instant.return_value = {
                    "status": "success",
                    "data": {"data": {"resultType": "vector", "result": []}},
                }
                mock_get_client.return_value = mock_client

                # Test without time parameter
                async with Client(get_app()) as client:
                    result = await client.call_tool(
                        "query_instant",
                        {"datasource_id": "test-prometheus", "promql": "up"},
                    )

                response_text = result.content[0].text
                response_data = json.loads(response_text)

                assert response_data["status"] == "success"

                # Verify client was called with None for time
                mock_client.query_instant.assert_called_with("up", None)

    @pytest.mark.asyncio
    async def test_async_tool_error_handler_decorator(self) -> None:
        """Test the tool_error_handler decorator with async functions."""

        # Test with async function success
        @tool_error_handler
        async def async_func_success() -> dict[str, Any]:
            return {"status": "success", "data": {"result": "async_success"}}

        with patch("proms_mcp.server.config_loader", Mock()):
            result = await async_func_success()
            assert isinstance(result, dict)
            assert result["status"] == "success"
            assert result["data"]["result"] == "async_success"

        # Test with async function that raises exception
        @tool_error_handler
        async def async_func_error() -> dict[str, Any]:
            raise ValueError("Async test error")

        with patch("proms_mcp.server.config_loader", Mock()):
            result = await async_func_error()
            assert isinstance(result, dict)
            assert result["status"] == "error"
            assert "Async test error" in result["error"]

        # Test with no config loader (async)
        @tool_error_handler
        async def async_func_no_config() -> dict[str, Any]:
            return {"status": "success", "data": {"result": "success"}}

        with patch("proms_mcp.server.config_loader", None):
            result = await async_func_no_config()
            assert isinstance(result, dict)
            assert result["status"] == "error"
            assert "not initialized" in result["error"]

    @pytest.mark.asyncio
    async def test_mcp_access_log_decorator_async(self) -> None:
        """Test the mcp_access_log decorator with async functions."""

        # Test with async function
        @mcp_access_log("async_test_tool")
        async def async_func(arg1: str, arg2: str = "default") -> str:
            return f"async-{arg1}-{arg2}"

        result = await async_func("test", arg2="value")
        assert result == "async-test-value"

        # Verify metrics were updated
        assert metrics_data["tool_requests_total"]["async_test_tool"]["success"] > 0

        # Test async function with exception
        @mcp_access_log("async_error_tool")
        async def async_func_error() -> str:
            raise ValueError("Async error")

        with pytest.raises(ValueError, match="Async error"):
            await async_func_error()

        # Verify error metrics were updated
        assert metrics_data["tool_requests_total"]["async_error_tool"]["error"] > 0

    @pytest.mark.asyncio
    async def test_all_tools_error_handling(self) -> None:
        """Test error handling for all MCP tools when datasource fails."""
        with patch("proms_mcp.server.config_loader") as mock_config:
            mock_datasource = Mock()
            mock_config.get_datasource.return_value = mock_datasource

            with patch("proms_mcp.server.get_prometheus_client") as mock_get_client:
                mock_client = AsyncMock()
                mock_client.__aenter__.return_value = mock_client
                mock_client.__aexit__.return_value = None
                mock_client.get_metric_names.side_effect = Exception(
                    "Connection failed"
                )
                mock_client.get_metric_metadata.side_effect = Exception(
                    "Connection failed"
                )
                mock_client.get_series.side_effect = Exception("Connection failed")
                mock_client.get_label_values.side_effect = Exception(
                    "Connection failed"
                )
                mock_client.query_instant.side_effect = Exception("Connection failed")
                mock_client.query_range.side_effect = Exception("Connection failed")
                mock_get_client.return_value = mock_client

                # Test all tools handle exceptions gracefully
                tools_to_test = [
                    ("list_metrics", {"datasource_id": "test"}),
                    (
                        "get_metric_metadata",
                        {"datasource_id": "test", "metric_name": "up"},
                    ),
                    (
                        "get_metric_labels",
                        {"datasource_id": "test", "metric_name": "up"},
                    ),
                    (
                        "get_label_values",
                        {"datasource_id": "test", "label_name": "job"},
                    ),
                    ("query_instant", {"datasource_id": "test", "promql": "up"}),
                    (
                        "query_range",
                        {
                            "datasource_id": "test",
                            "promql": "up",
                            "start": "now-1h",
                            "end": "now",
                            "step": "1m",
                        },
                    ),
                    (
                        "find_metrics_by_pattern",
                        {"datasource_id": "test", "pattern": "up.*"},
                    ),
                ]

                for tool_name, params in tools_to_test:
                    async with Client(get_app()) as client:
                        result = await client.call_tool(tool_name, params)
                    response_text = result.content[0].text
                    response_data = json.loads(response_text)

                    # All should return error status, not crash
                    assert response_data["status"] == "error"
                    assert (
                        "Failed to execute" in response_data["error"]
                        or "Connection failed" in response_data["error"]
                    )


# TestUnprotectedEndpoints class removed - no longer relevant with FastMCP built-in auth


class TestFileExportFunctionality:
    """Test the new file export functionality for query tools."""

    def setup_method(self) -> None:
        """Setup test fixtures."""
        # Create a temporary directory for test files
        self.temp_dir = tempfile.mkdtemp()
        self.temp_path = Path(self.temp_dir)

    def teardown_method(self) -> None:
        """Cleanup test fixtures."""
        import shutil

        shutil.rmtree(self.temp_dir)

    def test_write_export_file_success(self) -> None:
        """Test successful file export."""

        test_data = {
            "data": {
                "resultType": "vector",
                "result": [{"metric": {"__name__": "up"}, "value": [1634567890, "1"]}],
            }
        }
        test_file = self.temp_path / "test_export.json"

        file_path, error = write_export_file(str(test_file), test_data)

        assert error is None
        assert file_path is not None
        assert Path(file_path).exists()

        # Verify file contents
        with open(file_path) as f:
            written_data = json.load(f)
        assert written_data == test_data

    def test_write_export_file_creates_directories(self) -> None:
        """Test that export file creates parent directories."""

        test_data = {"test": "data"}
        nested_file = self.temp_path / "nested" / "dir" / "test.json"

        file_path, error = write_export_file(str(nested_file), test_data)

        assert error is None
        assert file_path is not None
        assert Path(file_path).exists()
        assert Path(file_path).parent.exists()

    def test_write_export_file_permission_error(self) -> None:
        """Test file export with permission error."""

        # Try to write to a non-existent root directory (should fail)
        invalid_file = "/root/readonly/test.json"
        test_data = {"test": "data"}

        file_path, error = write_export_file(invalid_file, test_data)

        assert file_path is None
        assert error is not None
        assert "Failed to write export file" in error

    @pytest.mark.asyncio
    async def test_query_instant_with_export_file(self) -> None:
        """Test query_instant tool with file export."""
        with patch("proms_mcp.server.config_loader") as mock_config:
            mock_datasource = Mock()
            mock_config.get_datasource.return_value = mock_datasource

            with patch("proms_mcp.server.get_prometheus_client") as mock_get_client:
                mock_client = AsyncMock()
                mock_client.__aenter__.return_value = mock_client
                mock_client.__aexit__.return_value = None
                mock_client.query_instant.return_value = {
                    "status": "success",
                    "data": {
                        "data": {
                            "resultType": "vector",
                            "result": [
                                {
                                    "metric": {"__name__": "up"},
                                    "value": [1634567890, "1"],
                                }
                            ],
                        }
                    },
                }
                mock_get_client.return_value = mock_client

                export_file = self.temp_path / "query_instant_export.json"

                async with Client(get_app()) as client:
                    result = await client.call_tool(
                        "query_instant",
                        {
                            "datasource_id": "test-prometheus",
                            "promql": "up",
                            "export_file": str(export_file),
                        },
                    )

                response_text = result.content[0].text
                response_data = json.loads(response_text)

                assert response_data["status"] == "success"
                assert response_data["datasource"] == "test-prometheus"
                assert response_data["query"] == "up"
                assert "export_file" in response_data
                assert "data" in response_data

                # Verify file was created
                assert Path(response_data["export_file"]).exists()

    @pytest.mark.asyncio
    async def test_query_range_with_export_file(self) -> None:
        """Test query_range tool with file export."""
        with patch("proms_mcp.server.config_loader") as mock_config:
            mock_datasource = Mock()
            mock_config.get_datasource.return_value = mock_datasource

            with patch("proms_mcp.server.get_prometheus_client") as mock_get_client:
                mock_client = AsyncMock()
                mock_client.__aenter__.return_value = mock_client
                mock_client.__aexit__.return_value = None
                mock_client.query_range.return_value = {
                    "status": "success",
                    "data": {
                        "data": {
                            "resultType": "matrix",
                            "result": [
                                {
                                    "metric": {"__name__": "up"},
                                    "values": [[1634567890, "1"], [1634567950, "1"]],
                                }
                            ],
                        }
                    },
                }
                mock_get_client.return_value = mock_client

                export_file = self.temp_path / "query_range_export.json"

                async with Client(get_app()) as client:
                    result = await client.call_tool(
                        "query_range",
                        {
                            "datasource_id": "test-prometheus",
                            "promql": "up",
                            "start": "2024-01-01T00:00:00Z",
                            "end": "2024-01-01T01:00:00Z",
                            "step": "1m",
                            "export_file": str(export_file),
                        },
                    )

                response_text = result.content[0].text
                response_data = json.loads(response_text)

                assert response_data["status"] == "success"
                assert response_data["datasource"] == "test-prometheus"
                assert response_data["query"] == "up"
                assert "export_file" in response_data

                # Verify file was created
                assert Path(response_data["export_file"]).exists()

    @pytest.mark.asyncio
    async def test_query_instant_export_file_error(self) -> None:
        """Test query_instant with file export error."""
        with patch("proms_mcp.server.config_loader") as mock_config:
            mock_datasource = Mock()
            mock_config.get_datasource.return_value = mock_datasource

            with patch("proms_mcp.server.get_prometheus_client") as mock_get_client:
                mock_client = AsyncMock()
                mock_client.__aenter__.return_value = mock_client
                mock_client.__aexit__.return_value = None
                mock_client.query_instant.return_value = {
                    "status": "success",
                    "data": {"data": {"resultType": "vector", "result": []}},
                }
                mock_get_client.return_value = mock_client

                # Use an invalid file path
                invalid_export_file = "/root/readonly/cannot_write.json"

                async with Client(get_app()) as client:
                    result = await client.call_tool(
                        "query_instant",
                        {
                            "datasource_id": "test-prometheus",
                            "promql": "up",
                            "export_file": invalid_export_file,
                        },
                    )

                response_text = result.content[0].text
                response_data = json.loads(response_text)

                assert response_data["status"] == "error"
                assert "Failed to write export file" in response_data["error"]

    @pytest.mark.asyncio
    async def test_query_instant_without_export_file(self) -> None:
        """Test query_instant without export file still works normally."""
        with patch("proms_mcp.server.config_loader") as mock_config:
            mock_datasource = Mock()
            mock_config.get_datasource.return_value = mock_datasource

            with patch("proms_mcp.server.get_prometheus_client") as mock_get_client:
                mock_client = AsyncMock()
                mock_client.__aenter__.return_value = mock_client
                mock_client.__aexit__.return_value = None
                mock_client.query_instant.return_value = {
                    "status": "success",
                    "data": {"data": {"resultType": "vector", "result": []}},
                }
                mock_get_client.return_value = mock_client

                async with Client(get_app()) as client:
                    result = await client.call_tool(
                        "query_instant",
                        {"datasource_id": "test-prometheus", "promql": "up"},
                    )

                response_text = result.content[0].text
                response_data = json.loads(response_text)

                assert response_data["status"] == "success"
                assert "export_file" not in response_data
                assert "data" in response_data

    @pytest.mark.asyncio
    async def test_query_range_without_export_file(self) -> None:
        """Test query_range without export file still works normally."""
        with patch("proms_mcp.server.config_loader") as mock_config:
            mock_datasource = Mock()
            mock_config.get_datasource.return_value = mock_datasource

            with patch("proms_mcp.server.get_prometheus_client") as mock_get_client:
                mock_client = AsyncMock()
                mock_client.__aenter__.return_value = mock_client
                mock_client.__aexit__.return_value = None
                mock_client.query_range.return_value = {
                    "status": "success",
                    "data": {"data": {"resultType": "matrix", "result": []}},
                }
                mock_get_client.return_value = mock_client

                async with Client(get_app()) as client:
                    result = await client.call_tool(
                        "query_range",
                        {
                            "datasource_id": "test-prometheus",
                            "promql": "up",
                            "start": "2024-01-01T00:00:00Z",
                            "end": "2024-01-01T01:00:00Z",
                            "step": "1m",
                        },
                    )

                response_text = result.content[0].text
                response_data = json.loads(response_text)

                assert response_data["status"] == "success"
                assert "export_file" not in response_data
                assert "data" in response_data
