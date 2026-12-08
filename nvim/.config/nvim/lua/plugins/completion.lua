return {
  {
    "hrsh7th/nvim-cmp",
    opts = function(_, opts)
      local cmp = require("cmp")
      -- Option + Space opens completion.
      opts.mapping["<M-Space>"] = cmp.mapping.complete()
    end,
  },
}
