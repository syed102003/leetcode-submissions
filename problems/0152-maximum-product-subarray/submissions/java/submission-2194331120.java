class Solution {
    public int maxProduct(int[] nums) {
        int preff=1;
        int suff=1;
        int n = nums.length;
        int ans = Integer.MIN_VALUE;
        for(int i=0;i<n;i++){
               if(preff==0)preff = 1;
               if(suff==0)suff = 1;

               preff = preff*nums[i];
               suff = suff*nums[n-1-i];
               ans = Math.max(ans,Math.max(preff,suff));
        }
          return ans;
    }
}
