"""Integration test — authenticates against a real Azure Databricks workspace.

Requires environment variables:
    DATABRICKS_HOST, DATABRICKS_CLIENT_ID,
    DATABRICKS_CLIENT_SECRET, AZURE_TENANT_ID
"""

import json

from deployer.auth_module import authenticate
from deployer.utils.logger import get_logger

_logger = get_logger("deployer.integration")


def test_authenticate_and_list_clusters():
    """Authenticate with real credentials and hit the Databricks API."""
    client = authenticate()
    response = client.get("/api/2.0/clusters/list")
    assert response.status_code == 200
    data = response.json()
    assert "clusters" in data or isinstance(data, dict)

    clusters = data.get("clusters", [])
    _logger.info(
        "Clusters retrieved",
        extra={
            "cluster_count": len(clusters),
            "clusters": [
                {
                    "cluster_name": c.get("cluster_name"),
                    "state": c.get("state"),
                    "cluster_id": c.get("cluster_id"),
                }
                for c in clusters
            ],
        },
    )
